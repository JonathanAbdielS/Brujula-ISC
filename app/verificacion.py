"""Verificación de la respuesta final: evita listas con materias inventadas.

Si el modelo escribe una lista en la que al menos dos renglones son materias reales de
la retícula, todos los renglones de esa lista deben serlo. Los que no existen se quitan
y se reporta qué se quitó. Las listas de temas o unidades (RAG) no se tocan, porque en
ellas no hay materias reales.
"""
from __future__ import annotations

import re

from .tools import buscar_materias

_ITEM = re.compile(r"^(\s*(?:[-*•]|\d+[.)])\s+)(.*)$")
_EXENTO = re.compile(r"especialidad|residencia|servicio social|complementari|cr[eé]ditos|semestre|optativa", re.I)


def _nombre(texto: str) -> str:
    t = re.sub(r"\*\*|__|`|\[|\]\([^)]*\)", "", texto)             # quita negritas, código y ligas
    return re.split(r"\s[(:–—-]\s?|[(:]", t, maxsplit=1)[0].strip(" .,;")


def depurar(respuesta: str) -> tuple[str, list[str]]:
    lineas = respuesta.split("\n")
    bloques, actual = [], []
    for i, linea in enumerate(lineas):                         # agrupar renglones consecutivos de lista
        if _ITEM.match(linea):
            actual.append(i)
        elif actual:
            bloques.append(actual)
            actual = []
    if actual:
        bloques.append(actual)

    quitar, quitadas = set(), []
    for bloque in bloques:
        reales, falsas = 0, []
        for i in bloque:
            nombre = _nombre(_ITEM.match(lineas[i]).group(2))
            if not nombre or len(nombre.split()) > 8 or _EXENTO.search(nombre):
                continue
            if buscar_materias(nombre):
                reales += 1
            else:
                falsas.append((i, nombre))
        if reales >= 2:                                         # es una lista de materias
            for i, nombre in falsas:
                quitar.add(i)
                quitadas.append(nombre)
    if not quitar:
        return respuesta, []
    return "\n".join(l for i, l in enumerate(lineas) if i not in quitar), quitadas
