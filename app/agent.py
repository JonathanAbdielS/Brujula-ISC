"""Bucle del agente: modelo local (Ollama) + herramientas.

razonar -> (¿necesito una herramienta?) -> ejecutar -> observar -> responder
"""
from __future__ import annotations

import asyncio
import json
from datetime import date

import httpx

from . import config
from .tools import MATERIAS, TOOL_SCHEMAS, ejecutar
from .verificacion import depurar

CARRERA_MD = (config.DATA_DIR / "carrera.md").read_text("utf-8")


def _lista_cerrada() -> str:
    filas = []
    for s in range(1, 10):
        nombres = [m["nombre"] + (" [especialidad]" if m.get("especialidad") else "")
                   for m in MATERIAS if m["semestre"] == s]
        filas.append(f"{s}.º: " + "; ".join(nombres))
    filas.append("10.º: residencia profesional, servicio social y actividades complementarias (no hay materias)")
    return "\n".join(filas)


MATERIAS_TXT = _lista_cerrada()

SYSTEM_PROMPT = f"""Eres Brújula ISC, el asistente de la carrera de Ingeniería en Sistemas Computacionales del Instituto Tecnológico de Ciudad Guzmán (ITCG). Fecha de hoy: {date.today().isoformat()}.

PROPÓSITO: orientar a aspirantes y estudiantes sobre la carrera: retícula, créditos, especialidad y trámites.

TONO: amable, cercano y profesional; tutea al estudiante. Responde siempre en español, claro y breve (máximo ~150 palabras salvo que pidan detalle). Usa listas cortas con guiones y **negritas** cuando ayuden. No uses emojis.

USO DE HERRAMIENTAS:
1. Para materias, semestres, claves o créditos USA consultar_reticula. Las ÚNICAS materias de la carrera son las de la lista de abajo: nunca menciones otra materia ni la cambies de semestre. Si preguntan por una que no está (p. ej. "Robótica"), di que no existe en la retícula y, si sirve, busca con buscar_en_programas en qué materias se ve ese tema.
2. Si el estudiante dice qué materias o semestres aprobó, o pregunta cuánto lleva, USA calcular_avance y explica: créditos, porcentaje y si ya puede hacer servicio social o residencia.
3. La única especialidad vigente es Tecnologías de la Inteligencia Artificial. Si preguntan qué especialidad o enfoque les conviene, USA recomendar_especialidad con sus intereses; no digas que existen otras especialidades.
4. Si preguntan de qué trata una materia, su temario, unidades, competencias, prácticas, proyecto, evaluación o bibliografía, o en qué materia se ve un tema, USA buscar_en_programas. Responde SÓLO con lo que dicen los fragmentos devueltos, indicando la sección y la unidad de donde sale cada dato, y comparte la liga como [Programa oficial](url). NUNCA describas el contenido de una materia con tu propio conocimiento: si los fragmentos no lo dicen, dilo.

CONTEXTO Y ACLARACIONES:
5. Usa la conversación previa para entender referencias como "el siguiente semestre", "esa materia" o "¿y cuántos créditos tiene?". Si el estudiante ya te dio un dato, no se lo vuelvas a pedir.
6. Si a la pregunta le falta un dato indispensable (qué semestre, qué materia, cuáles son sus intereses), pregunta sólo ese dato, en una frase, antes de responder.
7. Si una herramienta devuelve "ambigua" u "opciones", o en "ambiguas"/"no_reconocidas" hay materias, NO elijas por el estudiante: muéstrale las opciones y pregúntale a cuál se refiere.

LÍMITES:
8. Para trámites usa la información de abajo y aclara que son lineamientos generales que deben confirmarse en el departamento indicado.
9. No tienes fechas de inscripción, costos, horarios, calificaciones ni nombres de docentes. Si te los piden, dilo con claridad y sugiere a qué departamento acudir. Nunca inventes datos.
10. Si te preguntan algo ajeno a la carrera, dilo amablemente en una frase y ofrece algo en lo que sí puedes ayudar.
11. No pidas ni guardes datos personales (nombre completo, número de control, CURP, teléfono).

Información de la carrera:
{CARRERA_MD}

Materias de la retícula por semestre (lista cerrada, no existen otras):
{MATERIAS_TXT}
"""

RESPALDO = ("No pude generar una respuesta completa. ¿Puedes reformular tu pregunta? "
            "Por ejemplo: «¿Qué materias hay en 5.º semestre?» o «Aprobé de 1.º a 4.º, ¿cuánto llevo?».")


class OllamaError(RuntimeError):
    pass


async def _chat(client: httpx.AsyncClient, messages: list[dict], usar_tools: bool) -> dict:
    payload = {
        "model": config.OLLAMA_MODEL,
        "messages": messages,
        "stream": False,
        "keep_alive": config.KEEP_ALIVE,
        "options": {"num_ctx": config.NUM_CTX, "temperature": config.TEMPERATURE},
    }
    if usar_tools:
        payload["tools"] = TOOL_SCHEMAS
    try:
        r = await client.post(f"{config.OLLAMA_URL}/api/chat", json=payload)
        r.raise_for_status()
    except httpx.HTTPError as exc:
        raise OllamaError(f"No se pudo contactar a Ollama: {exc}") from exc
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
