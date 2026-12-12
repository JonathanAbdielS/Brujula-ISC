"""Pruebas del RAG sobre programas oficiales (con un PDF de ejemplo con la plantilla TecNM)."""
from pathlib import Path

import pytest
from pypdf import PdfReader

from app import rag, tools

PDF = Path(__file__).parent / "fixtures" / "programa_ejemplo.pdf"


@pytest.fixture()
def indice():
    texto = "\n".join(p.extract_text() for p in PdfReader(str(PDF)).pages)
    frags = rag.fragmentos_de_programa(texto, tools.buscar_materias("Visión Artificial")[0])
    ind = rag.Indice(frags)
    rag.usar_indice(ind)
    yield ind
    rag.usar_indice(None)


def test_secciones_de_la_plantilla_tecnm(indice):
    secciones = {f["seccion"] for f in indice.frags}
    assert {"Presentación", "Temario", "Prácticas", "Evaluación", "Fuentes de información"} <= secciones
    assert "Participantes" not in secciones                      # se omite por ser ruido
    assert not any("TecNM mayo" in f["texto"] for f in indice.frags)   # pies de página limpiados


def test_temario_por_unidad_en_orden(indice):
    unidades = [f["unidad"] for f in indice.seccion_completa("TID-2502", "Temario")]
    assert unidades == [1, 2, 3, 4, 5]


def test_bm25_encuentra_la_unidad_correcta(indice):
    assert indice.buscar("umbralización de Otsu", k=1)[0]["unidad"] == 3
    assert indice.buscar("¿cómo se evalúa?", k=1)[0]["seccion"] == "Evaluación"
    assert indice.buscar("bibliografía", k=1)[0]["seccion"] == "Fuentes de información"   # sinónimos


def test_de_que_trata_devuelve_presentacion_y_temario(indice):
    r = tools.buscar_en_programas("¿De qué trata Visión Artificial?", "Visión Artificial")
    secciones = [f["seccion"] for f in r["fragmentos"]]
    assert secciones[0] == "Presentación" and secciones.count("Temario") == 5
    assert r["programas_oficiales"]["Visión Artificial"].startswith("https://www.cdguzman.tecnm.mx/")
    assert "SÓLO" in r["instruccion"]
    assert sum(len(f["texto"]) for f in r["fragmentos"]) <= 2600     # resultado compacto: rápido en CPU


def test_busqueda_entre_todas_las_materias(indice):
    r = tools.buscar_en_programas("¿En qué materia se ven las redes neuronales convolucionales?")
    assert r["materias_en_resultados"][0] == "Visión Artificial"


def test_materia_ambigua_o_inexistente(indice):
    assert tools.buscar_en_programas("temas", "Cálculo")["ambigua"]
    assert tools.buscar_en_programas("temas", "Robótica")["encontrada"] is False


def test_programa_no_indexado_no_inventa(indice):
    r = tools.buscar_en_programas("temario", "Graficación", "temario")
    assert r["fragmentos"] == [] and "no inventes" in r["instruccion"]


def test_sin_indice_pide_solo_la_liga():
    rag.usar_indice(None)
    r = tools.buscar_en_programas("temario", "Visión Artificial")
    assert r["disponible"] is False and r["programa_oficial"].endswith(".pdf")


def test_frase_exacta_y_diversidad_entre_materias():
    redes = tools.buscar_materias("Redes de Computadoras")[0]
    profundo = tools.buscar_materias("Aprendizaje Profundo")[0]
    t_redes = ("2. Presentación\nLas redes de datos, redes LAN y redes WAN. Diseño de redes y redes inalámbricas.\n"
               "6. Temario\n1 Redes\n1.1. Modelos de redes OSI y TCP/IP.\n2 Redes conmutadas\n2.1. Redes Ethernet.\n")
    t_prof = ("2. Presentación\nAplica redes neuronales profundas a problemas de visión y lenguaje.\n"
              "6. Temario\n1 Redes neuronales\n1.1. Perceptrón multicapa.\n2 Redes convolucionales\n2.1. Capas.\n")
    ind = rag.Indice(rag.fragmentos_de_programa(t_redes, redes) + rag.fragmentos_de_programa(t_prof, profundo))
    rag.usar_indice(ind)
    try:
        r = tools.buscar_en_programas("¿En qué materia se ven las redes neuronales?")
        assert r["materias_en_resultados"][0] == "Aprendizaje Profundo"
        assert sum(f["materia"] == "Redes de Computadoras" for f in r["fragmentos"]) <= 2
    finally:
        rag.usar_indice(None)
