"""Enrutador por reglas: reconocimiento de entidades + elección determinista de herramienta.

Un modelo de 7B en CPU no siempre decide bien qué herramienta usar (a veces suma créditos
"de cabeza" o responde de memoria). Para las preguntas más comunes, este módulo extrae las
entidades del texto y decide la herramienta antes de llamar al modelo:

  - semestres: números con ordinal ("5.º", "5o", "quinto"), rangos ("de 1.º a 6.º",
    "hasta 4.º") y listas ("1, 2 y 3")
  - materias: menciones exactas por nombre, clave o alias ("POO", "LyA II"), y familias
    ambiguas ("Cálculo", "Taller de Investigación")
  - trámites acreditados: servicio social, residencia, actividades complementarias,
    respetando negaciones ("me falta el servicio social")

Devuelve una de tres decisiones:
  {"tipo": "forzar", "herramienta", "argumentos"}  -> se ejecuta la herramienta y el modelo redacta
  {"tipo": "aclaracion", "respuesta"}              -> se pregunta cuál materia, sin usar el modelo
  None                                             -> el modelo decide (con el historial)
"""
from __future__ import annotations

import re
import unicodedata

from .tools import MATERIAS, _INDICE, buscar_materias, normalizar

ORDINALES = {"primer": 1, "primero": 1, "segundo": 2, "tercer": 3, "tercero": 3, "cuarto": 4, "quinto": 5,
             "sexto": 6, "septimo": 7, "octavo": 8, "noveno": 9, "decimo": 10}
_NUM = r"(10|[1-9])"
_ORD = r"(?:\s*(?:o|er|ro|do|to|vo|no|mo)\b)?"           # 5o, 1er, 3ro (º y ° se quitan al normalizar)
_SEM = rf"(?:{_NUM}{_ORD}|({'|'.join(ORDINALES)}))"

# palabras que, solas, no bastan para pedir aclaración ("¿qué talleres hay?" no es ambigua)
_FAMILIAS_DE_UNA_PALABRA = {"calculo"}
_VACIAS = {"de", "la", "el", "y", "a", "en", "los", "las", "del", "al", "materia", "clase", "que", "se", "lleva"}

PIDE_CONTENIDO = re.compile(r"\b(de que (se )?trata|temario|unidades?|temas?|subtemas|bibliografia|libros|"
                            r"practicas?|evaluacion|se evalua|competencias?|proyecto|que se ve|que se aprende|"
                            r"contenido|en que consiste|explicame|de que va|que es|que se hace|para que sirve)\b")
PIDE_DATO = re.compile(r"\b(creditos?|vale|semestre|clave|horas|satca|cuando se lleva|en que semestre)\b")
PIDE_LISTA_SEMESTRE = re.compile(r"\b(materias|que (se )?(lleva|llevan|cursa|cursan|ve|ven|hay|tiene)|reticula)\b")
EN_QUE_MATERIA = re.compile(r"\b(en que|cuales?|que) materias? (se )?(ve|ven|estudia|estudian|aprende|aprenden|"
                            r"toca|tocan|imparte|incluye|incluyen|cubre)\b")
AVANCE = re.compile(r"\b(aprobe|aprobado|pase|pasado|curse|cursado|acredite|acreditado|termine|terminado|"
                    r"llevo|tengo aprobad\w*|cuanto llevo|mi avance|cuantos creditos tengo)\b")
NEGACION = re.compile(r"\b(sin|falta|faltan|no|todavia no|aun no|me falta|pendiente)\b")


def _n(texto: str) -> str:
    """Normaliza SIN convertir números a romanos (los semestres son números)."""
    t = unicodedata.normalize("NFD", str(texto).lower().replace("º", "").replace("°", ""))
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return " " + re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", t)).strip() + " "


def _n_materias(texto: str) -> str:
    """Normalización de las herramientas (con romanos) para reconocer nombres y alias de materias."""
    return " " + normalizar(texto.replace("º", "").replace("°", "")) + " "


def _num(grupo_num: str | None, grupo_ord: str | None) -> int | None:
    if grupo_num:
        return int(grupo_num)
    return ORDINALES.get(grupo_ord or "")


# ------------------------------------------------------------------ entidades
def semestres(texto: str) -> list[int]:
    """Extrae semestres: rangos, 'hasta N' y listas. Devuelve [] si no hay."""
    n = _n(texto)
    encontrados: set[int] = set()
    for m in re.finditer(rf"\b(?:de|del|desde)\s+(?:el\s+)?{_SEM}\s*(?:semestre\s*)?(?:a|al|hasta|y)\s+(?:el\s+)?{_SEM}", n):
        a, b = _num(m.group(1), m.group(2)), _num(m.group(3), m.group(4))
        if a and b and a <= b:
            encontrados.update(range(a, b + 1))
    for m in re.finditer(rf"\bhasta\s+(?:el\s+)?{_SEM}", n):
        b = _num(m.group(1), m.group(2))
        if b:
            encontrados.update(range(1, b + 1))
    # listas: "1, 2 y 3 semestre", "primero y segundo semestre", "5o semestre"
    for m in re.finditer(rf"((?:{_SEM}\s*(?:,|y)?\s*)+)\s*(?:semestres?)\b", n):
        for x in re.finditer(_SEM, m.group(1)):
            v = _num(x.group(1), x.group(2))
            if v:
                encontrados.add(v)
    for m in re.finditer(rf"\bsemestres?\s+{_SEM}", n):
        v = _num(m.group(1), m.group(2))
        if v:
            encontrados.add(v)
    for m in re.finditer(rf"\b({'|'.join(ORDINALES)})\b", n):        # "quinto" suelto
        encontrados.add(ORDINALES[m.group(1)])
    # "llevo 7 semestres (completos)" = del 1.º al 7.º
    for m in re.finditer(rf"\b(?:llevo|tengo|curse|aprobe|pase|termine)\s+(?:los\s+)?(?:primeros\s+)?{_NUM}\s+semestres\b", n):
        encontrados.update(range(1, int(m.group(1)) + 1))
    return sorted(s for s in encontrados if 1 <= s <= 10)


def menciones_exactas(texto: str) -> list[dict]:
    """Materias nombradas por nombre, clave o alias completos (la más larga gana)."""
    n = _n_materias(texto)
    halladas, ocupado = [], []
    for llave in sorted(_INDICE, key=len, reverse=True):
        for m in re.finditer(rf"(?<![a-z0-9]){re.escape(llave)}(?![a-z0-9])", n):
            if any(a < m.end() and m.start() < b for a, b in ocupado):
                continue
            ocupado.append((m.start(), m.end()))
            if _INDICE[llave] not in halladas:
                halladas.append(_INDICE[llave])
    return halladas


def familia_ambigua(texto: str) -> list[dict]:
    """'Cálculo', 'Taller de Investigación', 'Lenguajes y Autómatas' sin distinguir cuál."""
    if menciones_exactas(texto):
        return []
    tokens = [t for t in _n_materias(texto).split()]
    mejor: list[dict] = []
    for largo in (4, 3, 2, 1):
        for i in range(len(tokens) - largo + 1):
            ngrama = tokens[i:i + largo]
            utiles = [t for t in ngrama if t not in _VACIAS]
            if not utiles or ngrama[0] in _VACIAS or ngrama[-1] in _VACIAS:
                continue
            if len(utiles) == 1 and utiles[0] not in _FAMILIAS_DE_UNA_PALABRA:
                continue
            candidatas = buscar_materias(" ".join(ngrama))
            if len(candidatas) > 1 and all(set(utiles) <= set(normalizar(c["nombre"]).split()) for c in candidatas):
                if len(candidatas) > len(mejor):
                    mejor = candidatas
        if mejor:
            return mejor
    return []


def tramites(texto: str) -> dict:
    """Trámites acreditados, respetando negaciones cercanas ("me falta el servicio social")."""
    n = _n(texto)
    hallados = []
    for clave, patron in (("servicio_social", r"servicio social"), ("residencia", r"residencia"),
                          ("actividades_complementarias", r"(?:actividades )?complementarias")):
        m = re.search(rf"\b{patron}\b", n)
        if m:
            hallados.append((m.start(), m.end(), clave))
    salida, fin_ant, neg_ant = {}, None, False
    for ini, fin, clave in sorted(hallados):
        antes = n[max(0, ini - 25):ini]
        # "me falta el servicio social y la residencia": la negación se extiende por la coordinación
        coordinado = fin_ant is not None and re.fullmatch(r"\s*(?:y|ni|o)?\s*(?:la|el|las|los)?\s*", n[fin_ant:ini])
        negado = bool(NEGACION.search(antes)) or bool(re.search(r"\bni\s+(?:la|el|las|los)?\s*$", antes)) or \
            (bool(coordinado) and neg_ant)
        salida[clave], fin_ant, neg_ant = not negado, fin, negado
    return salida


# ------------------------------------------------------------------ decisión
def _aclaracion(opciones: list[dict], que: str) -> dict:
    lista = "\n".join(f"- **{m['nombre']}** ({m['semestre']}.º semestre)" for m in opciones)
    return {"tipo": "aclaracion",
            "respuesta": f"Hay varias materias que coinciden con «{que}». ¿A cuál te refieres?\n{lista}"}


def enrutar(texto: str) -> dict | None:
    n = _n(texto)
    if "siguiente" in n or "anterior" in n:            # referencias al contexto: decide el modelo
        return None

    # 1) avance de créditos
    if AVANCE.search(n):
        sems, trams, mats = semestres(texto), tramites(texto), menciones_exactas(texto)
        if sems or mats or trams:
            args: dict = {}
            if sems:
                args["semestres_completos"] = sems
            if mats:
                args["materias_aprobadas"] = [m["nombre"] for m in mats]
            args.update(trams)
            return {"tipo": "forzar", "herramienta": "calcular_avance", "argumentos": args}
        return None

    # 2) "¿en qué materia se ve X?" -> búsqueda en todos los programas
    if EN_QUE_MATERIA.search(n):
        return {"tipo": "forzar", "herramienta": "buscar_en_programas", "argumentos": {"consulta": texto}}

    mats = menciones_exactas(texto)
    # 3) pregunta sobre una materia ambigua -> aclaración sin modelo
    if not mats and (PIDE_CONTENIDO.search(n) or PIDE_DATO.search(n)):
        familia = familia_ambigua(texto)
        if familia:
            comun = " ".join(t for t in normalizar(familia[0]["nombre"]).split()
                             if all(t in normalizar(f["nombre"]).split() for f in familia))
            return _aclaracion(familia, comun or texto)

    # 4) una materia concreta
    if len(mats) == 1:
        m = mats[0]
        if PIDE_CONTENIDO.search(n):
            return {"tipo": "forzar", "herramienta": "buscar_en_programas",
                    "argumentos": {"consulta": texto, "materia": m["nombre"]}}
        if PIDE_DATO.search(n):
            return {"tipo": "forzar", "herramienta": "consultar_reticula", "argumentos": {"materia": m["nombre"]}}

    # 5) materias de un semestre
    sems = semestres(texto)
    if len(sems) == 1 and PIDE_LISTA_SEMESTRE.search(n) and not mats:
        return {"tipo": "forzar", "herramienta": "consultar_reticula", "argumentos": {"semestre": sems[0]}}
    return None


__all__ = ["enrutar", "semestres", "menciones_exactas", "familia_ambigua", "tramites", "MATERIAS"]
