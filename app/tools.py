"""Herramientas que el agente puede invocar (function calling de Ollama).

Toda la lógica es determinista: el modelo decide CUÁNDO usar una herramienta y
redacta la respuesta, pero los números (créditos, porcentajes, materias) salen de
aquí, no de la "memoria" del modelo.
"""
from __future__ import annotations

import difflib
import json
import re
import unicodedata
from typing import Any

from . import rag
from .config import DATA_DIR

RETICULA: dict = json.loads((DATA_DIR / "reticula.json").read_text("utf-8"))
ESPECIALIDADES: dict = json.loads((DATA_DIR / "especialidades.json").read_text("utf-8"))
MATERIAS: list[dict] = RETICULA["materias"]
CRED = RETICULA["creditos"]
TOTAL = CRED["total"]

_ROMANOS = {"1": "i", "2": "ii", "3": "iii"}


def normalizar(texto: str) -> str:
    """minúsculas, sin acentos ni signos, '2'->'ii', 'bases'->'base'."""
    t = unicodedata.normalize("NFD", str(texto).lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    tokens = [_ROMANOS.get(tok, tok) for tok in t.split()]
    tokens = ["base" if tok == "bases" else tok for tok in tokens]
    return " ".join(tokens)


# Índice: nombre / clave / alias normalizado -> materia
_INDICE: dict[str, dict] = {}
for _m in MATERIAS:
    for _llave in [_m["nombre"], _m["clave"], *_m.get("alias", [])]:
        _INDICE[normalizar(_llave)] = _m


_VACIAS = {"de", "la", "el", "y", "a", "en", "los", "las", "materia", "clase"}


def buscar_materias(texto: str) -> list[dict]:
    """0 = no existe · 1 = identificada · 2+ = ambigua (hay que preguntar cuál)."""
    n = normalizar(texto)
    if not n:
        return []
    if n in _INDICE:                                    # nombre, clave o alias exactos
        return [_INDICE[n]]
    tokens = set(n.split()) - _VACIAS
    if tokens:                                          # "calculo" -> las 4 de cálculo
        candidatas = {id(m): m for llave, m in _INDICE.items() if tokens <= set(llave.split())}
        if candidatas:
            return sorted(candidatas.values(), key=lambda m: (m["semestre"], m["nombre"]))
    parecidas = difflib.get_close_matches(n, list(_INDICE), n=1, cutoff=0.78)  # errores de dedo
    return [_INDICE[parecidas[0]]] if parecidas else []


def resolver_materia(texto: str) -> dict | None:
    """Sólo devuelve materia si la identificación es única."""
    encontradas = buscar_materias(texto)
    return encontradas[0] if len(encontradas) == 1 else None


def _opciones(materias: list[dict]) -> list[str]:
    return [f"{m['nombre']} ({m['semestre']}.º)" for m in materias]


def _como_lista(valor: Any) -> list:
    """Los modelos pequeños a veces mandan 'a, b y c' en lugar de una lista."""
    if valor is None:
        return []
    if isinstance(valor, list):
        return valor
    if isinstance(valor, str):
        return [p.strip() for p in re.split(r",|;|\n| y ", valor) if p.strip()]
    return [valor]


def _como_bool(valor: Any) -> bool:
    if isinstance(valor, str):
        return normalizar(valor) in {"true", "si", "yes", "1", "verdadero"}
    return bool(valor)


def _ficha(m: dict, con_url: bool = False) -> dict:
    f = {k: m[k] for k in ("clave", "nombre", "semestre", "creditos", "htp")}
    if m.get("especialidad"):
        f["especialidad"] = RETICULA["especialidad"]["nombre"]
    if con_url and m.get("programa_url"):
        f["programa_oficial"] = m["programa_url"]
    return f


# ---------------------------------------------------------------- herramienta 1
def consultar_reticula(semestre: Any = None, materia: str | None = None) -> dict:
    if materia:
        encontradas = buscar_materias(materia)
        if len(encontradas) > 1:
            return {"ambigua": True, "busqueda": materia, "opciones": _opciones(encontradas),
                    "instruccion": "Pregunta al estudiante a cuál de estas materias se refiere."}
        if not encontradas:
            return {"encontrada": False, "busqueda": materia,
                    "sugerencia": "No está en la retícula de ISC del ITCG. Pide que revise el nombre."}
        m = encontradas[0]
        companeras = [x["nombre"] for x in MATERIAS if x["semestre"] == m["semestre"] and x is not m]
        return {"encontrada": True, "materia": _ficha(m, con_url=True),
                "nota_htp": "HT-HP-créditos: horas teoría, horas práctica, créditos.",
                "mismo_semestre": companeras}

    if semestre not in (None, ""):
        try:
            s = int(semestre)
        except (TypeError, ValueError):
            return {"error": f"Semestre inválido: {semestre}"}
        if s == 10:
            return {"semestre": 10, "contenido": RETICULA["semestre_10"]}
        lista = [_ficha(m) for m in MATERIAS if m["semestre"] == s]
        if not lista:
            return {"error": f"La retícula va del semestre 1 al 10; no existe el {s}."}
        return {"semestre": s, "materias": lista, "creditos": sum(m["creditos"] for m in lista)}

    por_semestre = {}
    for m in MATERIAS:
        por_semestre.setdefault(m["semestre"], 0)
        por_semestre[m["semestre"]] += m["creditos"]
    return {"plan": RETICULA["plan"], "creditos": CRED, "especialidad": RETICULA["especialidad"],
            "creditos_por_semestre": por_semestre, "total_materias_genericas": len(MATERIAS)}


# ---------------------------------------------------------------- herramienta 2
def calcular_avance(materias_aprobadas: Any = None, semestres_completos: Any = None,
                    servicio_social: Any = False, residencia: Any = False,
                    actividades_complementarias: Any = False,
                    creditos_especialidad: Any = 0) -> dict:
    aprobadas: dict[str, dict] = {}
    no_reconocidas: list[str] = []
    ambiguas: dict[str, list[str]] = {}

    for s in _como_lista(semestres_completos):
        try:
            s = int(s)
        except (TypeError, ValueError):
            continue
        for m in MATERIAS:
            if m["semestre"] == s:
                aprobadas[m["clave"]] = m

    for texto in _como_lista(materias_aprobadas):
        encontradas = buscar_materias(str(texto))
        if len(encontradas) == 1:
            aprobadas[encontradas[0]["clave"]] = encontradas[0]
        elif encontradas:
            ambiguas[str(texto)] = _opciones(encontradas)
        else:
            no_reconocidas.append(str(texto))

    try:
        esp_extra = max(0, int(creditos_especialidad or 0))  # p. ej. de una especialidad anterior
    except (TypeError, ValueError):
        esp_extra = 0
    ss, res, ac = _como_bool(servicio_social), _como_bool(residencia), _como_bool(actividades_complementarias)

    cred_materias = sum(m["creditos"] for m in aprobadas.values() if not m.get("especialidad"))
    esp = min(CRED["especialidad"],
              esp_extra + sum(m["creditos"] for m in aprobadas.values() if m.get("especialidad")))
    total = (cred_materias + esp + (CRED["servicio_social"] if ss else 0)
             + (CRED["residencia_profesional"] if res else 0)
             + (CRED["actividades_complementarias"] if ac else 0))
    pct = round(100 * total / TOTAL, 1)

    pendientes: dict[int, list[str]] = {}
    for m in MATERIAS:
        if m["clave"] not in aprobadas:
            pendientes.setdefault(m["semestre"], []).append(m["nombre"])

    return {
        "creditos_aprobados": total,
        "creditos_totales": TOTAL,
        "porcentaje": pct,
        "desglose": {
            "materias_genericas": f"{cred_materias}/{CRED['estructura_generica']}",
            "especialidad": f"{esp}/{CRED['especialidad']}",
            "servicio_social": ss, "residencia": res, "actividades_complementarias": ac,
        },
        "materias_aprobadas": len(aprobadas),
        "claves_aprobadas": sorted(aprobadas),
        "no_reconocidas": no_reconocidas,
        "ambiguas": ambiguas,
        "aviso": ("Hay materias ambiguas o no reconocidas que NO se contaron; pregunta al estudiante a cuáles se refiere."
                  if ambiguas or no_reconocidas else ""),
        "pendientes_por_semestre": pendientes,
        "hitos": {
            "servicio_social": "ya acreditado" if ss else ("puede iniciarlo (>=70 % de créditos)" if pct >= 70 else "aún no: requiere 70 % de créditos"),
            "residencia": "ya acreditada" if res else (
                "cumple créditos y servicio social" if pct >= 80 and ss else
                "cumple el 80 % de créditos, pero falta acreditar el servicio social" if pct >= 80 else
                "aún no: requiere 80 % de créditos" + ("" if ss else " y el servicio social acreditado")),
            "nota": "Lineamientos generales TecNM; confirmar en el ITCG.",
        },
    }


# ---------------------------------------------------------------- herramienta 3
def recomendar_especialidad(intereses: Any = None) -> dict:
    vigente = ESPECIALIDADES["especialidad_vigente"]
    texto = " " + normalizar(" ".join(map(str, _como_lista(intereses)))) + " "
    todos = {normalizar(kw) for p in ESPECIALIDADES["perfiles"] for kw in p["palabras_clave"]
             if f" {normalizar(kw)} " in texto}
    # "redes neuronales" no debe contar también como "redes"
    validos = {k for k in todos if not any(k != o and f" {k} " in f" {o} " for o in todos)}
    ranking = []
    for perfil in ESPECIALIDADES["perfiles"]:
        hits = [kw for kw in perfil["palabras_clave"] if normalizar(kw) in validos]
        ranking.append((len(hits), hits, perfil))
    ranking.sort(key=lambda r: r[0], reverse=True)
    top = [r for r in ranking if r[0] > 0][:3]

    resultado = {"especialidad_vigente": vigente, "nota": ESPECIALIDADES["nota"]}
    if not top:
        resultado["perfiles_afines"] = []
        resultado["mensaje"] = ("No identifiqué intereses concretos. Pregunta qué disfruta "
                                "(programar apps, hardware, datos, redes, gestión…).")
        resultado["perfiles_disponibles"] = [p["nombre"] for p in ESPECIALIDADES["perfiles"]]
        return resultado
    resultado["perfiles_afines"] = [{
        "nombre": p["nombre"], "puntaje": score, "intereses_que_coinciden": hits,
        "descripcion": p["descripcion"], "materias_relacionadas": p["materias_relacionadas"],
        "campo_laboral": p["campo_laboral"],
    } for score, hits, p in top]
    return resultado


# ---------------------------------------------------------------- herramienta 4 (RAG)
_GENERAL = set(rag.tokens("de que trata descripcion resumen sobre explica explicame cuentame informacion acerca"))


def _frag(f: dict) -> dict:
    return {"materia": f["materia"], "clave": f["clave"], "semestre": f["semestre"], "seccion": f["seccion"],
            "unidad": f["unidad"], "texto": f["texto"][:1200], "programa_oficial": f["url"]}


def buscar_en_programas(consulta: str = "", materia: str | None = None, seccion: str | None = None) -> dict:
    """Recupera fragmentos de los programas oficiales (PDF) para responder sobre su contenido."""
    ind = rag.indice()
    m = None
    if materia:
        encontradas = buscar_materias(materia)
        if len(encontradas) > 1:
            return {"ambigua": True, "busqueda": materia, "opciones": _opciones(encontradas),
                    "instruccion": "Pregunta al estudiante a cuál de estas materias se refiere."}
        if not encontradas:
            return {"encontrada": False, "busqueda": materia,
                    "instruccion": "Esa materia no existe en la retícula de ISC del ITCG. Dilo; no inventes."}
        m = encontradas[0]
    if ind is None:
        return {"disponible": False, "programa_oficial": m.get("programa_url") if m else None,
                "instruccion": "El contenido de los programas no está indexado. NO describas el contenido: "
                               "comparte sólo la liga del programa oficial."}

    sec = rag.ALIAS_SECCION.get(rag.normalizar(seccion or "").strip()) or (
        seccion if seccion in rag.SECCIONES.values() else None) or rag.seccion_de(consulta)
    claves = {m["clave"]} if m else None
    pregunta = set(rag.tokens(consulta)) - _GENERAL - (set(rag.tokens(m["nombre"])) if m else set())

    if m and sec == "Temario":                               # temario completo y en orden
        frags = ind.seccion_completa(m["clave"], "Temario")
    elif m and not pregunta and not sec:                     # "¿de qué trata X?"
        frags = ind.seccion_completa(m["clave"], "Presentación", 1600) + \
            ind.seccion_completa(m["clave"], "Competencias a desarrollar", 800) + \
            ind.seccion_completa(m["clave"], "Temario", 2600)
    else:
        frags = ind.buscar(consulta or (m["nombre"] if m else ""), claves, sec, k=5)
        if not frags and sec:
            frags = ind.buscar(consulta, claves, None, k=5)
    if not frags:
        return {"fragmentos": [], "programa_oficial": m.get("programa_url") if m else None,
                "instruccion": "No se encontró en los programas oficiales. Dilo con claridad; no inventes contenido."}
    materias = list(dict.fromkeys(f["materia"] for f in frags))
    return {
        "fragmentos": [_frag(f) for f in frags],
        "materias_en_resultados": materias,
        "instruccion": ("Responde SÓLO con lo que dicen estos fragmentos del programa oficial. Indica la sección "
                        "(y la unidad, si aplica) de donde sale cada dato. No agregues temas que no aparezcan. "
                        "Al final comparte la liga del programa oficial."),
    }


# ---------------------------------------------------------------- registro
FUNCIONES = {
    "buscar_en_programas": buscar_en_programas,
    "consultar_reticula": consultar_reticula,
    "calcular_avance": calcular_avance,
    "recomendar_especialidad": recomendar_especialidad,
}

TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "consultar_reticula",
        "description": "Consulta la retícula oficial de ISC: materias de un semestre, datos de una materia (clave, créditos, semestre) o el resumen de créditos de la carrera. Úsala SIEMPRE que pregunten por materias, semestres o créditos.",
        "parameters": {"type": "object", "properties": {
            "semestre": {"type": "integer", "description": "Número de semestre (1 a 10)."},
            "materia": {"type": "string", "description": "Nombre o clave de una materia."},
        }},
    }},
    {"type": "function", "function": {
        "name": "calcular_avance",
        "description": "Calcula créditos aprobados, porcentaje de avance, materias pendientes y si cumple requisitos de servicio social y residencia.",
        "parameters": {"type": "object", "properties": {
            "materias_aprobadas": {"type": "array", "items": {"type": "string"}, "description": "Nombres o claves de materias aprobadas sueltas (incluye las de especialidad)."},
            "semestres_completos": {"type": "array", "items": {"type": "integer"}, "description": "Semestres aprobados por completo, p. ej. [1,2,3]."},
            "servicio_social": {"type": "boolean", "description": "¿Ya acreditó el servicio social?"},
            "residencia": {"type": "boolean", "description": "¿Ya acreditó la residencia profesional?"},
            "actividades_complementarias": {"type": "boolean", "description": "¿Ya tiene los 5 créditos complementarios?"},
            "creditos_especialidad": {"type": "integer", "description": "Sólo si cursó materias de una especialidad ANTERIOR que no están en la retícula: sus créditos (0 a 25)."},
        }},
    }},
    {"type": "function", "function": {
        "name": "recomendar_especialidad",
        "description": "Explica la especialidad vigente (Tecnologías de la Inteligencia Artificial) y qué perfil profesional encaja mejor con los intereses del estudiante.",
        "parameters": {"type": "object", "properties": {
            "intereses": {"type": "array", "items": {"type": "string"}, "description": "Temas que le gustan, p. ej. ['robótica', 'inteligencia artificial']."},
        }, "required": ["intereses"]},
    }},
    {"type": "function", "function": {
        "name": "buscar_en_programas",
        "description": "Busca en los PDF de los programas oficiales de las materias. Úsala SIEMPRE que pregunten de qué trata una materia, su temario, unidades, temas, competencias, prácticas, proyecto, evaluación o bibliografía, o en qué materia se ve un tema.",
        "parameters": {"type": "object", "properties": {
            "consulta": {"type": "string", "description": "La pregunta o el tema a buscar, p. ej. 'redes neuronales convolucionales'."},
            "materia": {"type": "string", "description": "Materia concreta, si la pregunta es sobre una. Omítela para buscar en todas."},
            "seccion": {"type": "string", "enum": ["temario", "presentacion", "competencias", "previas", "practicas",
                                                    "proyecto", "evaluacion", "bibliografia", "actividades"],
                        "description": "Sección del programa, si la pregunta pide una en particular."},
        }, "required": ["consulta"]},
    }},
]


def ejecutar(nombre: str, argumentos: Any) -> dict:
    if isinstance(argumentos, str):
        try:
            argumentos = json.loads(argumentos or "{}")
        except json.JSONDecodeError:
            argumentos = {}
    funcion = FUNCIONES.get(nombre)
    if not funcion:
        return {"error": f"Herramienta desconocida: {nombre}"}
    validos = funcion.__code__.co_varnames[: funcion.__code__.co_argcount]
    limpios = {k: v for k, v in (argumentos or {}).items() if k in validos}
    try:
        return funcion(**limpios)
    except Exception as exc:  # el modelo nunca debe tumbar el servidor
        return {"error": f"Fallo al ejecutar {nombre}: {exc}"}
