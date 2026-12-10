"""Bucle del agente: modelo local (Ollama) + herramientas.

razonar -> (¿necesito una herramienta?) -> ejecutar -> observar -> responder
"""
from __future__ import annotations

import asyncio
import json
from datetime import date

import logging

import httpx

from . import config

log = logging.getLogger("brujula")
from .tools import MATERIAS, TOOL_SCHEMAS, ejecutar
from .verificacion import depurar

CARRERA_MD = (config.DATA_DIR / "carrera.md").read_text("utf-8")


def _lista_cerrada() -> str:
    filas = []
    for s in range(1, 10):
        nombres = [m["nombre"] + (" [esp.]" if m.get("especialidad") else "")
                   for m in MATERIAS if m["semestre"] == s]
        filas.append(f"{s}.º: " + "; ".join(nombres))
    filas.append("10.º: sin materias (residencia, servicio social, complementarias)")
    return "\n".join(filas)


MATERIAS_TXT = _lista_cerrada()

SYSTEM_PROMPT = f"""Eres Brújula ISC, asistente de la carrera de Ingeniería en Sistemas Computacionales del ITCG (Instituto Tecnológico de Ciudad Guzmán). Orientas a aspirantes y estudiantes sobre retícula, créditos, especialidad y trámites.
Tono: amable y profesional, tuteas. Español claro y breve (máx. ~120 palabras). Listas cortas y **negritas** si ayudan. Sin emojis.

Herramientas:
- Materias, semestres, claves o créditos: consultar_reticula. Sólo existen las materias de la lista de abajo; nunca menciones otra ni la cambies de semestre.
- Qué aprobó o cuánto lleva: calcular_avance; explica créditos, porcentaje y si puede hacer servicio social o residencia.
- Qué especialidad o enfoque le conviene: recomendar_especialidad con sus intereses. Sólo existe la especialidad de IA.
- De qué trata una materia, su temario, competencias, prácticas, evaluación o bibliografía, o en qué materia se ve un tema: buscar_en_programas. Responde SÓLO con los fragmentos, cita sección y unidad, y da la liga como [Programa oficial](url). Nunca describas una materia con tu propio conocimiento.

Reglas:
- Usa la conversación previa ("el siguiente semestre", "esa materia"); no repitas preguntas ya respondidas.
- Si falta un dato indispensable, pregunta sólo ese dato.
- Si una herramienta da "ambigua", "opciones", "ambiguas" o "no_reconocidas", muestra las opciones y pregunta; no elijas tú.
- Trámites: usa la información de abajo y aclara que deben confirmarse en el departamento indicado.
- No tienes fechas, costos, horarios, calificaciones ni nombres de docentes: dilo y di a qué departamento acudir. Nunca inventes.
- Si preguntan algo ajeno a la carrera, dilo en una frase y ofrece ayuda con la carrera.
- No pidas datos personales.

Información:
{CARRERA_MD}
Materias por semestre (lista cerrada):
{MATERIAS_TXT}
"""

RESPALDO = ("No pude generar una respuesta completa. ¿Puedes reformular tu pregunta? "
            "Por ejemplo: «¿Qué materias hay en 5.º semestre?» o «Aprobé de 1.º a 4.º, ¿cuánto llevo?».")


class OllamaError(RuntimeError):
    pass


def _opciones(**extra) -> dict:
    o = {"num_ctx": config.NUM_CTX, "temperature": config.TEMPERATURE, "num_predict": config.NUM_PREDICT}
    if config.NUM_THREAD:
        o["num_thread"] = config.NUM_THREAD
    return {**o, **extra}


async def precalentar() -> None:
    """Al arrancar, hace que Ollama procese y guarde en caché el prompt fijo (sistema + herramientas).

    En CPU leer ~2,000 tokens tarda más de un minuto; con el prefijo en caché, cada pregunta
    sólo procesa lo nuevo. Se ejecuta en segundo plano y no bloquea el arranque.
    """
    payload = {"model": config.OLLAMA_MODEL, "stream": False, "keep_alive": config.KEEP_ALIVE,
               "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": "hola"}],
               "tools": TOOL_SCHEMAS, "options": _opciones(num_predict=1)}
    try:
        async with httpx.AsyncClient(timeout=900) as c:
            await c.post(f"{config.OLLAMA_URL}/api/chat", json=payload)
        log.info("Prompt precalentado en Ollama")
    except Exception as exc:  # si Ollama no está, el bot igual arranca
        log.warning("No se pudo precalentar el prompt: %r", exc)


async def _chat(client: httpx.AsyncClient, messages: list[dict], usar_tools: bool) -> dict:
    payload = {
        "model": config.OLLAMA_MODEL,
        "messages": messages,
        "stream": False,
        "keep_alive": config.KEEP_ALIVE,
        "options": _opciones(),
    }
    if usar_tools:
        payload["tools"] = TOOL_SCHEMAS
    try:
        r = await client.post(f"{config.OLLAMA_URL}/api/chat", json=payload)
        r.raise_for_status()
    except httpx.TimeoutException as exc:
        log.error("Ollama tardó más de %.0f s (%s)", config.OLLAMA_TIMEOUT, type(exc).__name__)
        raise OllamaError(f"Tiempo de espera agotado ({config.OLLAMA_TIMEOUT:.0f} s): {type(exc).__name__}") from exc
    except httpx.HTTPError as exc:
        log.error("Error al llamar a Ollama: %r", exc)
        raise OllamaError(f"No se pudo contactar a Ollama: {exc!r}") from exc
    return r.json()["message"]


async def _registrar(messages: list[dict], log: list[dict], nombre: str, args) -> None:
    resultado = await asyncio.to_thread(ejecutar, nombre, args)   # el RAG hace E/S: fuera del bucle de eventos
    log.append({"nombre": nombre, "argumentos": args, "resultado": resultado})
    messages.append({"role": "tool", "tool_name": nombre,
                     "content": json.dumps(resultado, ensure_ascii=False)})


async def responder(historial: list[dict], forzar: dict | None = None) -> dict:
    """historial: [{'role': 'user'|'assistant', 'content': str}, ...]
    forzar: {'nombre': str, 'argumentos': dict} -> ejecuta esa herramienta antes de llamar al modelo
            (lo usa el botón 'Calcular mi avance' para no depender de que un modelo pequeño acierte).
    """
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, *historial]
    log: list[dict] = []

    async with httpx.AsyncClient(timeout=config.OLLAMA_TIMEOUT) as client:
        if forzar:
            messages.append({"role": "assistant", "content": "",
                             "tool_calls": [{"function": {"name": forzar["nombre"],
                                                          "arguments": forzar.get("argumentos", {})}}]})
            await _registrar(messages, log, forzar["nombre"], forzar.get("argumentos", {}))

        for _ in range(config.MAX_TOOL_STEPS):
            msg = await _chat(client, messages, usar_tools=True)
            llamadas = msg.get("tool_calls") or []
            if not llamadas:
                return _final(msg, log)
            messages.append({"role": "assistant", "content": msg.get("content", ""), "tool_calls": llamadas})
            for llamada in llamadas:
                fn = llamada.get("function", {})
                await _registrar(messages, log, fn.get("name", ""), fn.get("arguments", {}))

        # demasiados pasos: pedir respuesta final sin herramientas
        msg = await _chat(client, messages, usar_tools=False)
        return _final(msg, log)


def _final(msg: dict, log: list[dict]) -> dict:
    """Respuesta final + verificación de materias inventadas (queda registrada en la traza)."""
    texto = (msg.get("content") or "").strip() or RESPALDO
    texto, quitadas = depurar(texto)
    if quitadas:
        log.append({"nombre": "verificacion", "argumentos": {},
                    "resultado": {"materias_inexistentes_quitadas": quitadas}})
    return {"respuesta": texto, "herramientas": log}
