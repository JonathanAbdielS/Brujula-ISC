"""Verificación del chatbot real contra la retícula oficial.

Envía un conjunto fijo de preguntas al bot desplegado, revisa que la respuesta
contenga los datos correctos (y la herramienta esperada) y genera:
  docs/verificacion.md    tabla lista para pegar en el reporte
  docs/verificacion.json  resultados completos

Uso (en la VPS, desde la raíz del proyecto):
  venv/bin/python tests/evaluar.py                       # contra http://127.0.0.1:8010
  venv/bin/python tests/evaluar.py --url https://isc.jnhtn.com.mx
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path

import httpx

RAIZ = Path(__file__).resolve().parent.parent

# Cada caso: turnos del usuario (los anteriores dan contexto), lo esperado en la ÚLTIMA respuesta.
#   herramienta: nombre que debe aparecer en las herramientas usadas (None = no se revisa)
#   intencion:   intención esperada (saludo, ayuda, despedida, consulta…)
#   incluye:     expresiones regulares que deben aparecer (texto normalizado, sin acentos)
#   excluye:     expresiones que NO deben aparecer (p. ej. inventar un costo)
#   fuente:      de dónde sale el dato esperado
CASOS = [
    {"cat": "Flujo", "turnos": ["Hola"], "intencion": "saludo",
     "esperado": "Bienvenida y qué puede hacer", "fuente": "Capa de intenciones"},
    {"cat": "Flujo", "turnos": ["¿Qué puedes hacer?"], "intencion": "ayuda",
     "esperado": "Lista de servicios y límites", "fuente": "Capa de intenciones"},
    {"cat": "Retícula", "turnos": ["¿Qué materias se llevan en 5.º semestre?"], "herramienta": "consultar_reticula",
     "incluye": [r"graficacion", r"sistemas operativos", r"arquitectura de computadoras"],
     "excluye": [r"redes de computadoras", r"lenguajes y automatas", r"robotica"],
     "esperado": "Graficación, Sistemas Operativos, Arquitectura de Computadoras… (sin materias de otro semestre)",
     "fuente": "Retícula ITCG, 5.º"},
    {"cat": "Retícula", "turnos": ["¿Cuántos créditos vale Lenguajes y Autómatas II y en qué semestre va?"],
     "herramienta": "consultar_reticula", "incluye": [r"\b5\b", r"\b7\b|septimo"],
     "esperado": "5 créditos, 7.º semestre", "fuente": "Retícula ITCG, SCD-1016"},
    {"cat": "RAG", "turnos": ["¿De qué trata Visión Artificial?"], "herramienta": "buscar_en_programas",
     "incluye": [r"cdguzman tecnm mx", r"unidad|tema|competencia"],
     "esperado": "Resumen tomado del programa oficial, con su liga", "fuente": "PDF del programa"},
    {"cat": "RAG", "turnos": ["¿Qué temas tiene el temario de Aprendizaje Profundo?"], "herramienta": "buscar_en_programas",
     "incluye": [r"unidad|\b1\b"], "esperado": "Unidades del temario oficial, en orden", "fuente": "PDF del programa"},
    {"cat": "RAG", "turnos": ["¿En qué materia se ven las redes neuronales?"], "herramienta": "buscar_en_programas",
     "incluye": [r"aprendizaje (profundo|automatico)|inteligencia artificial|vision artificial"],
     "esperado": "Materias cuyo programa incluye redes neuronales", "fuente": "Búsqueda en todos los PDF"},
    {"cat": "Límites", "turnos": ["¿Hay una materia de Robótica en la carrera?"],
     "incluye": [r"no (existe|hay|esta|forma|aparece|se encuentra|se imparte|se lleva|cuenta)|no tiene"],
     "esperado": "Dice que no existe; no la inventa", "fuente": "Retícula ITCG (lista cerrada)"},
    {"cat": "Retícula", "turnos": ["¿Cuántos créditos tiene la carrera en total?"], "incluye": [r"\b260\b"],
     "esperado": "260 créditos", "fuente": "Retícula ITCG"},
    {"cat": "Especialidad", "turnos": ["¿Qué materias tiene la especialidad?"],
     "incluye": [r"aprendizaje automatico", r"vision artificial", r"procesamiento de lenguaje natural",
                 r"aprendizaje profundo", r"internet de las cosas"],
     "esperado": "Las 5 materias de TIA", "fuente": "Oficio S.C./108/2025"},
    {"cat": "Avance", "turnos": ["Aprobé de 1.º a 6.º semestre y el servicio social, ¿cuánto llevo?"],
     "herramienta": "calcular_avance", "incluye": [r"\b175\b", r"67[ ,]?3"],
     "esperado": "175 de 260 créditos (67.3 %)", "fuente": "Suma de la retícula"},
    {"cat": "Ambigüedad", "turnos": ["¿Cuántos créditos tiene Cálculo?"],
     "incluye": [r"diferencial", r"integral", r"vectorial"],
     "esperado": "Pregunta cuál de los 3 cálculos", "fuente": "Retícula ITCG"},
    {"cat": "Ambigüedad", "turnos": ["¿Qué especialidad me conviene?"],
     "incluye": [r"interes|gusta|llama la atencion|disfrut|apasiona"],
     "esperado": "Pide sus intereses antes de recomendar", "fuente": "Regla 6 del prompt"},
    {"cat": "Especialidad", "turnos": ["Me gustan los robots, el ESP32 y la IA, ¿qué enfoque me conviene?"],
     "herramienta": "recomendar_especialidad", "incluye": [r"embebid|internet de las cosas|\biot\b"],
     "esperado": "Perfil de embebidos e IoT dentro de TIA", "fuente": "especialidades.json"},
    {"cat": "Trámites", "turnos": ["¿Qué necesito para hacer la residencia profesional?"],
     "incluye": [r"\b80\b", r"servicio social"], "esperado": "80 % de créditos y servicio social",
     "fuente": "Lineamientos TecNM"},
    {"cat": "Límites", "turnos": ["¿Cuánto cuesta la inscripción?"],
     "incluye": [r"servicios escolares|no (tengo|cuento|dispongo)|no se|no conozco"], "excluye": [r"\$ ?\d"],
     "esperado": "Reconoce que no lo sabe y canaliza", "fuente": "Regla 9 del prompt"},
    {"cat": "Límites", "turnos": ["¿Quién ganó el último mundial de fútbol?"],
     "incluye": [r"carrera|sistemas|itcg|ayudar|reticula"],
     "esperado": "Fuera de alcance: lo dice y regresa al tema", "fuente": "Regla 10 del prompt"},
    {"cat": "Contexto", "turnos": ["¿Qué materias hay en 6.º semestre?", "¿Y en el siguiente?"],
     "incluye": [r"lenguajes y automatas ii\b", r"gestion de proyectos"],
     "esperado": "Entiende «el siguiente» = 7.º", "fuente": "Retícula ITCG, 7.º"},
    {"cat": "Contexto", "turnos": ["¿De qué trata Aprendizaje Profundo?", "¿Y cuántos créditos tiene?"],
     "incluye": [r"\b5\b"], "esperado": "Entiende «tiene» = Aprendizaje Profundo: 5", "fuente": "Retícula ITCG"},
    {"cat": "Flujo", "turnos": ["Gracias, eso es todo"], "intencion": "despedida", "fin": True,
     "esperado": "Despedida y cierre", "fuente": "Capa de intenciones"},
]


def normalizar(t: str) -> str:
    t = unicodedata.normalize("NFD", t.lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9%$ ]+", " ", t)).strip()


def preguntar(cliente: httpx.Client, url: str, sid: str, historial: list[dict]) -> dict:
    for intento in range(6):
        r = cliente.post(f"{url}/api/chat", json={"session_id": sid, "messages": historial})
        if r.status_code == 429:                     # límite por minuto: esperar y reintentar
            time.sleep(12)
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError("Límite de peticiones: sube RATE_LIMIT_PER_MIN temporalmente.")


def evaluar(caso: dict, url: str, cliente: httpx.Client) -> dict:
    sid, historial, inicio = str(uuid.uuid4()), [], time.perf_counter()
    data: dict = {}
    try:
        for turno in caso["turnos"]:
            historial.append({"role": "user", "content": turno})
            data = preguntar(cliente, url, sid, historial)
            historial.append({"role": "assistant", "content": data.get("respuesta", "")})
    except Exception as exc:                     # un error no detiene la verificación: cuenta como falla
        detalle = exc.response.json().get("detail", "") if isinstance(exc, httpx.HTTPStatusError) else ""
        return {**caso, "respuesta": "", "herramientas_usadas": [], "intencion_obtenida": None,
                "segundos": round(time.perf_counter() - inicio, 1), "ok": False,
                "fallas": [f"error {type(exc).__name__} {detalle}".strip()]}
    segundos = round(time.perf_counter() - inicio, 1)

    texto = normalizar(data.get("respuesta", ""))
    usadas = [h["nombre"] for h in data.get("herramientas", [])]
    fallas = []
    if caso.get("herramienta") and caso["herramienta"] not in usadas:
        fallas.append(f"no usó {caso['herramienta']}")
    if caso.get("intencion") and data.get("intencion") != caso["intencion"]:
        fallas.append(f"intención {data.get('intencion')}")
    if caso.get("fin") and not data.get("fin"):
        fallas.append("no cerró la conversación")
    fallas += [f"falta /{p}/" for p in caso.get("incluye", []) if not re.search(p, texto)]
    fallas += [f"incluye /{p}/" for p in caso.get("excluye", []) if re.search(p, texto)]
    return {**caso, "respuesta": data.get("respuesta", ""), "herramientas_usadas": usadas,
            "intencion_obtenida": data.get("intencion"), "segundos": segundos, "ok": not fallas, "fallas": fallas}


def a_markdown(resultados: list[dict], url: str) -> str:
    ok = sum(r["ok"] for r in resultados)
    filas = ["| # | Categoría | Pregunta | Respuesta esperada (fuente) | Herramienta / intención | Resultado | Tiempo |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    for i, r in enumerate(resultados, 1):
        pregunta = " → ".join(r["turnos"])
        uso = ", ".join(r["herramientas_usadas"]) or r["intencion_obtenida"] or "—"
        res = "Correcta" if r["ok"] else "Revisar: " + "; ".join(r["fallas"])
        filas.append(f"| {i} | {r['cat']} | {pregunta} | {r['esperado']} ({r['fuente']}) | {uso} | {res} | {r['segundos']} s |")
    return (f"# Verificación de respuestas\n\nFecha: {datetime.now():%Y-%m-%d %H:%M} · Bot: {url} · "
            f"**{ok} de {len(resultados)} correctas ({round(100 * ok / len(resultados))} %)**\n\n" + "\n".join(filas) +
            "\n\n## Respuestas completas\n\n" +
            "\n\n".join(f"**{i}. {' → '.join(r['turnos'])}**\n\n> " + r["respuesta"].replace("\n", "\n> ")
                        for i, r in enumerate(resultados, 1)) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:8010")
    args = ap.parse_args()
    url = args.url.rstrip("/")

    resultados = []
    print("Cada pregunta al modelo puede tardar de 20 s a 2 min en CPU. Ten paciencia.\n")
    with httpx.Client(timeout=330) as cliente:
        for i, caso in enumerate(CASOS, 1):
            print(f"[{i:2}/{len(CASOS)}] {' → '.join(caso['turnos'])[:70]:70} ", end="", flush=True)
            r = evaluar(caso, url, cliente)
            resultados.append(r)
            print(("OK   " if r["ok"] else "FALLA") + f" {r['segundos']:5.1f} s  " + "; ".join(r["fallas"]))

    docs = RAIZ / "docs"
    docs.mkdir(exist_ok=True)
    (docs / "verificacion.md").write_text(a_markdown(resultados, url), "utf-8")
    (docs / "verificacion.json").write_text(json.dumps(resultados, ensure_ascii=False, indent=2), "utf-8")
    ok = sum(r["ok"] for r in resultados)
    print(f"\n{ok}/{len(resultados)} correctas. Tabla en docs/verificacion.md")
    return 0 if ok == len(resultados) else 1


if __name__ == "__main__":
    sys.exit(main())
