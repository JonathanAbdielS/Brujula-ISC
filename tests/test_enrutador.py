"""Enrutador por reglas: entidades (semestres, materias, trámites) y herramienta elegida."""
import pytest

from app.enrutador import enrutar, familia_ambigua, menciones_exactas, semestres, tramites


@pytest.mark.parametrize("texto, esperado", [
    ("Aprobé de 1.º a 6.º semestre", [1, 2, 3, 4, 5, 6]),
    ("aprobé del primer al tercer semestre", [1, 2, 3]),
    ("ya pasé hasta 4o semestre", [1, 2, 3, 4]),
    ("llevo 7 semestres completos", [1, 2, 3, 4, 5, 6, 7]),
    ("aprobé primero y segundo semestre", [1, 2]),
    ("materias del semestre 8", [8]),
    ("¿qué hay en quinto?", [5]),
    ("¿qué es POO?", []),
])
def test_semestres(texto, esperado):
    assert semestres(texto) == esperado


def test_tramites_con_negacion():
    assert tramites("aprobé todo y el servicio social") == {"servicio_social": True}
    assert tramites("me falta el servicio social y la residencia") == {"servicio_social": False, "residencia": False}


def test_menciones_y_familias():
    assert [m["nombre"] for m in menciones_exactas("¿cuántos créditos vale LyA 2?")] == ["Lenguajes y Autómatas II"]
    assert [m["nombre"] for m in familia_ambigua("¿Cuántos créditos tiene Cálculo?")] == [
        "Cálculo Diferencial", "Cálculo Integral", "Cálculo Vectorial"]
    assert familia_ambigua("¿cuántos créditos tiene cálculo integral?") == []
    assert familia_ambigua("¿Qué talleres hay?") == []          # una palabra genérica no es ambigüedad


@pytest.mark.parametrize("texto, herramienta, argumentos", [
    ("¿Qué materias se llevan en 5.º semestre?", "consultar_reticula", {"semestre": 5}),
    ("Aprobé de 1.º a 6.º semestre y el servicio social, ¿cuánto llevo?", "calcular_avance",
     {"semestres_completos": [1, 2, 3, 4, 5, 6], "servicio_social": True}),
    ("¿Cuántos créditos vale Lenguajes y Autómatas II?", "consultar_reticula", {"materia": "Lenguajes y Autómatas II"}),
    ("¿De qué trata Visión Artificial?", "buscar_en_programas",
     {"consulta": "¿De qué trata Visión Artificial?", "materia": "Visión Artificial"}),
    ("¿En qué materia se ven las redes neuronales?", "buscar_en_programas",
     {"consulta": "¿En qué materia se ven las redes neuronales?"}),
])
def test_herramienta_elegida(texto, herramienta, argumentos):
    r = enrutar(texto)
    assert r["tipo"] == "forzar" and r["herramienta"] == herramienta and r["argumentos"] == argumentos


def test_aclaracion_sin_modelo():
    r = enrutar("¿Cuántos créditos tiene Cálculo?")
    assert r["tipo"] == "aclaracion"
    assert all(x in r["respuesta"] for x in ("Diferencial", "Integral", "Vectorial"))


@pytest.mark.parametrize("texto", ["¿Y en el siguiente?", "¿Y cuántos créditos tiene?", "¿Qué necesito para la residencia?",
                                   "Me gustan los robots y la IA", "¿Hay una materia de Robótica?"])
def test_lo_demas_lo_decide_el_modelo(texto):
    assert enrutar(texto) is None
