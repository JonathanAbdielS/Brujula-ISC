"""Clasificador de intenciones por reglas (capa previa al modelo).

Atiende de forma inmediata y determinista los mensajes de cortesía: saludo,
agradecimiento, despedida y "¿qué puedes hacer?". Todo lo demás (o un mensaje de
cortesía que también trae una pregunta, p. ej. "gracias, ¿y en 7.º?") pasa al
modelo de lenguaje.

Pasos de PLN: normalización (minúsculas, sin acentos ni signos), tokenización,
eliminación de palabras de relleno y comparación contra léxicos por intención.
"""
from __future__ import annotations

import re
import unicodedata

SALUDOS = {"hola", "holi", "holis", "buenas", "buen dia", "buenos dias", "buenas tardes",
           "buenas noches", "hey", "que tal", "saludos", "hello", "hi", "que onda"}
AGRADECIMIENTOS = {"gracias", "muchas gracias", "mil gracias", "te agradezco", "thanks",
                   "excelente gracias", "perfecto gracias", "ok gracias", "va gracias"}
DESPEDIDAS = {"adios", "bye", "hasta luego", "nos vemos", "chao", "chau", "hasta pronto",
              "eso es todo", "es todo", "seria todo", "ya es todo", "no gracias", "nada mas",
              "ya no", "ya termine", "terminamos", "me voy", "hasta manana", "listo eso es todo"}
AYUDA = {"ayuda", "que puedes hacer", "que haces", "como funcionas", "que sabes hacer",
         "en que me ayudas", "en que me puedes ayudar", "que eres", "quien eres", "menu",
         "opciones", "help"}

# palabras que no cambian la intención ("ok", "muy", "por favor"…)
RELLENO = {"ok", "okay", "va", "vale", "bueno", "pues", "muy", "por", "favor", "porfa", "y",
           "entonces", "brujula", "bot", "oye", "amigo", "ya", "si", "sale", "perfecto",
           "excelente", "genial", "super", "listo", "de", "nada", "todo", "eso", "es", "seria",
           "a", "ti", "tu", "me", "muchas", "mil", "te", "agradezco"}

# si aparece cualquiera de estas, el mensaje trae una consulta real -> al modelo
SENALES_CONSULTA = re.compile(
    r"\b(que|cual|cuales|cuanto|cuantos|cuantas|como|donde|cuando|quien|materia|materias|"
    r"semestre|credito|creditos|especialidad|residencia|servicio|reticula|aprobe|llevo|tramite|"
    r"titulacion|ingles|calcula|recomienda|dime|explica)\b")

RESPUESTAS = {
    "saludo": ("¡Hola! Soy **Brújula**, el asistente de Ingeniería en Sistemas Computacionales del ITCG. "
               "Puedo decirte qué materias lleva cada semestre, calcular tus créditos y orientarte sobre "
               "la especialidad en Inteligencia Artificial. ¿Qué te gustaría saber?"),
    "ayuda": ("Esto es lo que puedo hacer:\n"
              "- **Retícula:** materias por semestre, créditos, claves y el programa oficial de cada materia.\n"
              "- **Avance:** dime qué semestres o materias aprobaste (o márcalas en *Mi retícula*) y calculo "
              "tus créditos y si ya puedes hacer servicio social o residencia.\n"
              "- **Especialidad:** te explico Tecnologías de la Inteligencia Artificial y qué enfoque va con tus intereses.\n"
              "- **Trámites:** servicio social, residencia, titulación e inglés.\n\n"
              "No tengo fechas de inscripción, costos ni horarios; para eso te digo a qué departamento acudir."),
    "agradecimiento": "¡Con gusto! ¿Hay algo más de la carrera en lo que te pueda ayudar?",
    "despedida": ("¡Hasta pronto! Espero haberte ayudado. Recuerda confirmar los trámites en el departamento "
                  "correspondiente del ITCG. Si necesitas algo más, inicia una **nueva conversación**."),
}


def normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFD", str(texto).lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = re.sub(r"[^a-z0-9? ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _contiene(frase_norm: str, lexico: set[str]) -> bool:
    return any(re.search(rf"\b{re.escape(e)}\b", frase_norm) for e in lexico)


def _sobra(frase_norm: str, lexicos: list[set[str]]) -> list[str]:
    """Palabras que quedan tras quitar las expresiones de los léxicos y el relleno."""
    resto = f" {frase_norm.replace('?', ' ')} "
    # la expresión más larga primero: "no gracias" antes que "gracias"
    for e in sorted(set().union(*lexicos), key=len, reverse=True):
        resto = re.sub(rf"\b{re.escape(e)}\b", " ", resto)
    return [t for t in resto.split() if t not in RELLENO]


def clasificar(mensaje: str) -> dict | None:
    """Devuelve {'intencion', 'respuesta', 'fin'} o None si el mensaje debe ir al modelo."""
    n = normalizar(mensaje)
    if not n:
        return None
    # se buscan señales de consulta DESPUÉS de quitar las fórmulas de cortesía ("qué onda", "qué tal")
    sin_cortesia = f" {n.replace('?', ' ')} "
    for e in sorted(SALUDOS | AGRADECIMIENTOS | DESPEDIDAS, key=len, reverse=True):
        sin_cortesia = re.sub(rf"\b{re.escape(e)}\b", " ", sin_cortesia)
    tiene_consulta = bool(SENALES_CONSULTA.search(sin_cortesia))

    # "¿qué puedes hacer?" sí lleva "?" y "que": se revisa antes que lo demás
    if _contiene(n, AYUDA) and not _sobra(n, [AYUDA, SALUDOS]):
        return {"intencion": "ayuda", "respuesta": RESPUESTAS["ayuda"], "fin": False}
    if tiene_consulta:
        return None

    lexicos = [SALUDOS, AGRADECIMIENTOS, DESPEDIDAS]
    if _sobra(n, lexicos):          # quedan palabras con contenido -> no es sólo cortesía
        return None
    if _contiene(n, DESPEDIDAS):  # "gracias, eso es todo" es despedida, no agradecimiento
        return {"intencion": "despedida", "respuesta": RESPUESTAS["despedida"], "fin": True}
    if _contiene(n, AGRADECIMIENTOS):
        return {"intencion": "agradecimiento", "respuesta": RESPUESTAS["agradecimiento"], "fin": False}
    if _contiene(n, SALUDOS):
        return {"intencion": "saludo", "respuesta": RESPUESTAS["saludo"], "fin": False}
    return None
