"""RAG sobre los programas oficiales de las materias (PDF del ITCG).

Indexación (una vez, en la VPS):  scripts/indexar_programas.py
  PDF -> texto -> limpieza -> secciones de la plantilla TecNM -> fragmentos -> índice

Recuperación (en cada consulta):
  - BM25 sobre texto normalizado (léxico: coincide con palabras exactas del programa)
  - Similitud coseno con embeddings de Ollama (semántico: "redes neuronales" ~ "perceptrón")
  - Fusión de ambos rankings con Reciprocal Rank Fusion (RRF)
Si no hay modelo de embeddings, funciona sólo con BM25.
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from collections import Counter
from pathlib import Path

from . import config

# ------------------------------------------------------------------ texto
STOPWORDS = set("""
a al algo algunas algunos ante antes como con contra cual cuales cuando de del desde donde dos e el ella
ellas ellos en entre era es esa ese eso esta este esto estos estas fue ha hay la las le les lo los mas me
mi mismo mucho muy nada ni no nos o otra otro para pero poco por porque que quien se ser si sin sobre su
sus tambien tan te tiene todo tu un una uno unos unas y ya yo materia materias asignatura tema temas
trata tratan ve ven ves cual cuales que se como
""".split())

SECCIONES = {   # número de sección en la plantilla TecNM -> nombre corto
    1: "Datos generales", 2: "Presentación", 3: "Participantes", 4: "Competencias a desarrollar",
    5: "Competencias previas", 6: "Temario", 7: "Actividades de aprendizaje", 8: "Prácticas",
    9: "Proyecto de asignatura", 10: "Evaluación", 11: "Fuentes de información",
}
ALIAS_SECCION = {
    "temario": "Temario", "unidades": "Temario", "contenido": "Temario", "presentacion": "Presentación",
    "competencias": "Competencias a desarrollar", "competencia": "Competencias a desarrollar",
    "previas": "Competencias previas", "practicas": "Prácticas", "practica": "Prácticas",
    "proyecto": "Proyecto de asignatura", "evaluacion": "Evaluación", "fuentes": "Fuentes de información",
    "bibliografia": "Fuentes de información", "actividades": "Actividades de aprendizaje",
}
SINONIMOS = {   # palabras con las que la gente pregunta por cada sección
    "Presentación": "de que trata descripcion caracterizacion aporta perfil intencion didactica objetivo",
    "Temario": "temario unidades temas subtemas contenido que se ve",
    "Competencias a desarrollar": "competencias objetivo aprendizaje que aprendo",
    "Competencias previas": "requisitos conocimientos previos antes necesito saber",
    "Prácticas": "practicas laboratorio ejercicios",
    "Proyecto de asignatura": "proyecto final",
    "Evaluación": "evaluacion calificacion como se evalua examen rubrica",
    "Fuentes de información": "bibliografia libros referencias fuentes lecturas",
    "Actividades de aprendizaje": "actividades tareas",
}
OMITIR = {"Participantes"}          # lista de institutos que diseñaron el programa: ruido para el bot

_RE_SECCION = re.compile(
    r"^\s*(1[01]|[1-9])\s*\.?\s*(datos generales|presentaci|participantes|competencias? previas|"
    r"competencia\(?s?\)? a desarrollar|competencias? (?:especificas?|genericas?)|temario|actividades de aprendizaje|"
    r"pr[aá]ctica|proyecto|evaluaci[oó]n|fuentes de informaci)", re.I)
_RE_BASURA = re.compile(r"(©\s*TecNM.*|P[aá]gina\s*\|?\s*\d+(\s*de\s*\d+)?|^\s*\d+\s*$)", re.I)


def normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFD", str(texto).lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9 ]+", " ", t)


def tokens(texto: str) -> list[str]:
    """Normaliza, quita palabras vacías y aplica un truncado como raíz ("neuronales" -> "neuron")."""
    return [t[:6] for t in normalizar(texto).split() if t not in STOPWORDS and len(t) > 1]


def limpiar(texto: str) -> str:
    lineas = []
    for linea in texto.splitlines():
        linea = _RE_BASURA.sub("", linea).strip()
        if linea:
            lineas.append(re.sub(r"\s{2,}", " ", linea))
    return "\n".join(lineas)


def dividir_secciones(texto: str) -> list[tuple[str, str]]:
    """Corta el programa en las secciones numeradas de la plantilla TecNM."""
    partes: list[tuple[str, list[str]]] = [("Datos generales", [])]
    visto = set()
    for linea in texto.splitlines():
        m = _RE_SECCION.match(linea)
        num = int(m.group(1)) if m else None
        if m and num not in visto and num in SECCIONES:   # el índice puede repetir encabezados: sólo la 1.ª vez
            visto.add(num)
            partes.append((SECCIONES[num], [linea]))
        else:
            partes[-1][1].append(linea)
    return [(nombre, "\n".join(lineas).strip()) for nombre, lineas in partes if "\n".join(lineas).strip()]


def _unidad(texto: str) -> int | None:
    m = re.search(r"(?m)^\s*(\d{1,2})\.\d", texto) or re.search(r"(?m)^\s*(\d{1,2})\s+[A-ZÁÉÍÓÚ]", texto)
    return int(m.group(1)) if m else None


def fragmentar(texto: str, tam: int = 900, solape: int = 150) -> list[str]:
    """Fragmentos de ~tam caracteres cortando en fin de línea, con solape para no partir ideas."""
    lineas, frags, actual = texto.splitlines(), [], ""
    for linea in lineas:
        if len(actual) + len(linea) + 1 > tam and actual:
            frags.append(actual.strip())
            actual = actual[-solape:].split("\n", 1)[-1] if solape else ""
        actual += linea + "\n"
    if actual.strip():
        frags.append(actual.strip())
    return frags


def fragmentar_temario(texto: str, tam: int = 900) -> list[str]:
    """El temario se corta por unidad (1, 2, 3…) para que cada fragmento sea una unidad completa."""
    bloques, actual, unidad_actual = [], [], None
    for linea in texto.splitlines():
        m = re.match(r"^\s*(\d{1,2})(?:\.\d+)*\.?\s", linea)
        u = int(m.group(1)) if m else unidad_actual
        if u != unidad_actual and actual:
            bloques.append("\n".join(actual))
            actual = []
        unidad_actual = u
        actual.append(linea)
    if actual:
        bloques.append("\n".join(actual))
    salida = []
    for b in bloques:                               # una unidad muy larga se subdivide
        salida.extend(fragmentar(b, tam, 0) if len(b) > tam * 1.6 else [b])
    return salida


def fragmentos_de_programa(texto: str, materia: dict) -> list[dict]:
    salida = []
    for seccion, contenido in dividir_secciones(limpiar(texto)):
        if seccion in OMITIR:
            continue
        piezas = fragmentar_temario(contenido) if seccion == "Temario" else fragmentar(contenido)
        for pieza in piezas:
            if len(pieza) < 40:
                continue
            salida.append({
                "clave": materia["clave"], "materia": materia["nombre"], "semestre": materia["semestre"],
                "seccion": seccion, "unidad": _unidad(pieza) if seccion == "Temario" else None,
                "texto": pieza, "url": materia.get("programa_url", ""),
            })
    return salida


# ------------------------------------------------------------------ índice
class Indice:
    def __init__(self, fragmentos: list[dict], embeddings=None, modelo_emb: str = ""):
        self.frags = fragmentos
        self.modelo_emb = modelo_emb
        self.emb = embeddings                       # numpy (n, d) normalizado, o None
        self.docs = [tokens(f"{f['materia']} {f['seccion']} {SINONIMOS.get(f['seccion'], '')} {f['texto']}")
                     for f in fragmentos]
        self.largos = [len(d) for d in self.docs]
        self.promedio = (sum(self.largos) / len(self.largos)) if self.largos else 1
        self.tf = [Counter(d) for d in self.docs]
        df = Counter(t for d in self.docs for t in set(d))
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def bm25(self, consulta: str, candidatos: list[int], k1: float = 1.5, b: float = 0.75) -> list[tuple[int, float]]:
        q = tokens(consulta)
        res = []
        for i in candidatos:
            s = 0.0
            for t in q:
                f = self.tf[i].get(t)
                if f:
                    s += self.idf[t] * f * (k1 + 1) / (f + k1 * (1 - b + b * self.largos[i] / self.promedio))
            if s > 0:
                res.append((i, s))
        return sorted(res, key=lambda x: -x[1])

    def semantica(self, consulta: str, candidatos: list[int]) -> list[tuple[int, float]]:
        if self.emb is None or not candidatos:
            return []
        try:
            import numpy as np
            v = embeber([consulta], self.modelo_emb)[0]
        except Exception:
            return []
        sims = self.emb[candidatos] @ (np.asarray(v, dtype="float32") / (np.linalg.norm(v) or 1))
        orden = np.argsort(-sims)
        return [(candidatos[j], float(sims[j])) for j in orden[:50]]

    def buscar(self, consulta: str, claves: set[str] | None = None, seccion: str | None = None,
               k: int = 5) -> list[dict]:
        candidatos = [i for i, f in enumerate(self.frags)
                      if (not claves or f["clave"] in claves) and (not seccion or f["seccion"] == seccion)]
        if not candidatos:
            return []
        lex, sem = self.bm25(consulta, candidatos), self.semantica(consulta, candidatos)
        puntaje: dict[int, float] = {}
        for ranking in (lex[:50], sem):              # Reciprocal Rank Fusion
            for pos, (i, _) in enumerate(ranking):
                puntaje[i] = puntaje.get(i, 0) + 1 / (60 + pos)
        # frase exacta: "redes neuronales" pesa más que "redes" suelta (evita Redes de Computadoras)
        frases = frases_clave(consulta)
        for i in list(puntaje):
            texto = " " + normalizar(self.frags[i]["texto"]) + " "
            puntaje[i] += sum(2 / 60 for f in frases if f" {f} " in texto)
        if not puntaje and claves:                   # consulta general sobre una materia ("¿de qué trata?")
            puntaje = {i: 1.0 for i in candidatos}
        orden = sorted(puntaje, key=lambda i: -puntaje[i])
        if not claves:                               # entre todas las materias: máx. 2 fragmentos por materia
            por_materia: dict[str, int] = {}
            filtrado = []
            for i in orden:
                c = self.frags[i]["clave"]
                if por_materia.get(c, 0) < 2:
                    filtrado.append(i)
                    por_materia[c] = por_materia.get(c, 0) + 1
            orden = filtrado
        return [{**self.frags[i], "relevancia": round(puntaje[i], 4)} for i in orden[:k]]

    def seccion_completa(self, clave: str, seccion: str, limite: int = 4500) -> list[dict]:
        salida, total = [], 0
        for f in self.frags:
            if f["clave"] == clave and f["seccion"] == seccion:
                if total + len(f["texto"]) > limite:
                    break
                salida.append(f)
                total += len(f["texto"])
        return salida


def frases_clave(texto: str) -> list[str]:
    """Pares de palabras con contenido consecutivas: "redes neuronales", "vision artificial"."""
    palabras = [t for t in normalizar(texto).split() if len(t) > 2]
    frases = []
    for a, b in zip(palabras, palabras[1:]):
        if a not in STOPWORDS and b not in STOPWORDS:
            frases.append(f"{a} {b}")
    return frases


def seccion_de(texto: str) -> str | None:
    """Si la pregunta nombra una sección ("bibliografía", "temario"…), devuelve su nombre canónico."""
    for palabra in normalizar(texto).split():
        if palabra in ALIAS_SECCION:
            return ALIAS_SECCION[palabra]
    return None


def embeber(textos: list[str], modelo: str) -> list[list[float]]:
    import httpx
    r = httpx.post(f"{config.OLLAMA_URL}/api/embed", json={"model": modelo, "input": textos}, timeout=120)
    r.raise_for_status()
    return r.json()["embeddings"]


_INDICE: Indice | None = None
_CARGADO = False


def cargar(directorio: Path | None = None) -> Indice | None:
    """Carga el índice construido por scripts/indexar_programas.py (o None si no existe)."""
    global _INDICE, _CARGADO
    directorio = directorio or config.INDEX_DIR
    _CARGADO = True
    archivo = directorio / "fragmentos.json"
    if not archivo.exists():
        _INDICE = None
        return None
    meta = json.loads(archivo.read_text("utf-8"))
    emb = None
    if (directorio / "embeddings.npy").exists():
        try:
            import numpy as np
            emb = np.load(directorio / "embeddings.npy")
        except Exception:
            emb = None
    _INDICE = Indice(meta["fragmentos"], emb, meta.get("modelo_embeddings", ""))
    return _INDICE


def indice() -> Indice | None:
    if not _CARGADO:
        cargar()
    return _INDICE


def usar_indice(ind: Indice | None) -> None:
    """Para pruebas: inyecta un índice en memoria."""
    global _INDICE, _CARGADO
    _INDICE, _CARGADO = ind, True
