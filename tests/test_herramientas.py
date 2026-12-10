"""Pruebas de las herramientas: los datos deben coincidir con la retícula oficial."""
from app.tools import MATERIAS, buscar_materias, calcular_avance, consultar_reticula, recomendar_especialidad

CREDITOS_POR_SEMESTRE = {1: 27, 2: 28, 3: 28, 4: 29, 5: 25, 6: 28, 7: 24, 8: 27, 9: 19}  # PDF del ITCG


def test_creditos_por_semestre_coinciden_con_el_pdf():
    for sem, esperado in CREDITOS_POR_SEMESTRE.items():
        assert consultar_reticula(semestre=sem)["creditos"] == esperado


def test_total_de_materias_y_creditos():
    assert sum(m["creditos"] for m in MATERIAS) == 235          # 210 genéricos + 25 de especialidad
    assert consultar_reticula()["creditos"]["total"] == 260


def test_materias_de_especialidad_en_8_y_9():
    esp = {m["nombre"]: m["semestre"] for m in MATERIAS if m.get("especialidad")}
    assert esp == {"Aprendizaje Automático": 8, "Visión Artificial": 8, "Procesamiento de Lenguaje Natural": 9,
                   "Aprendizaje Profundo": 9, "Internet de las Cosas": 9}


def test_consulta_de_materia_con_programa_oficial():
    m = consultar_reticula(materia="vision artificial")["materia"]
    assert m["semestre"] == 8 and m["programa_oficial"].startswith("https://www.cdguzman.tecnm.mx/")


def test_alias_y_errores_de_dedo():
    assert buscar_materias("LyA 2")[0]["nombre"] == "Lenguajes y Autómatas II"
    assert buscar_materias("POO")[0]["nombre"] == "Programación Orientada a Objetos"
    assert buscar_materias("visión artifical")[0]["nombre"] == "Visión Artificial"


def test_materia_ambigua_pide_aclaracion():
    r = consultar_reticula(materia="Lenguajes y Autómatas")
    assert r["ambigua"] and len(r["opciones"]) == 2


def test_materia_inexistente():
    assert consultar_reticula(materia="Química Orgánica")["encontrada"] is False


def test_semestre_10_y_fuera_de_rango():
    assert "Residencia" in consultar_reticula(semestre=10)["contenido"][0]
    assert "error" in consultar_reticula(semestre=12)
    assert "error" in consultar_reticula(semestre="x")


def test_avance_1_a_6_con_servicio_social():
    r = calcular_avance(semestres_completos=[1, 2, 3, 4, 5, 6], servicio_social=True)
    assert r["creditos_aprobados"] == 175 and r["porcentaje"] == 67.3
    assert "requiere 80" in r["hitos"]["residencia"]


def test_avance_carrera_completa():
    r = calcular_avance(semestres_completos=list(range(1, 10)), servicio_social=True, residencia=True,
                        actividades_complementarias=True)
    assert r["creditos_aprobados"] == 260 and r["porcentaje"] == 100.0


def test_avance_no_cuenta_ambiguas_ni_inexistentes():
    r = calcular_avance(materias_aprobadas=["POO", "calculo", "cocina"])
    assert r["creditos_aprobados"] == 5
    assert "calculo" in r["ambiguas"] and r["no_reconocidas"] == ["cocina"] and r["aviso"]


def test_avance_acepta_texto_en_lugar_de_lista():
    assert calcular_avance(semestres_completos="1, 2")["creditos_aprobados"] == 55


def test_recomendacion_por_intereses():
    r = recomendar_especialidad(["robots", "esp32", "redes neuronales"])
    nombres = [p["nombre"] for p in r["perfiles_afines"]]
    assert nombres[0] == "Sistemas embebidos e IoT"
    assert "Redes, infraestructura y ciberseguridad" not in nombres   # "redes neuronales" no es redes
    assert r["especialidad_vigente"]["clave"] == "ISIE-TIA-2025-01"


def test_recomendacion_sin_intereses_pide_mas_datos():
    r = recomendar_especialidad("me gusta cocinar")
    assert r["perfiles_afines"] == [] and "Pregunta" in r["mensaje"]
