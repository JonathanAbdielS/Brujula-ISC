"""La respuesta final no puede listar materias que no existen en la retícula."""
from app.verificacion import depurar


def test_quita_materia_inventada_de_una_lista_de_materias():
    texto = "En 5.º:\n- **Graficación** (4)\n- Sistemas Operativos (4)\n- Robótica Industrial (5)\nListo."
    limpio, quitadas = depurar(texto)
    assert quitadas == ["Robótica Industrial"] and "Robótica" not in limpio and "Graficación" in limpio


def test_no_toca_listas_de_temas():
    texto = "Temario:\n1. Fundamentos de la imagen digital\n2. Segmentación\n3. Reconocimiento de objetos"
    assert depurar(texto) == (texto, [])


def test_respeta_renglones_de_especialidad_y_creditos():
    texto = "- Graficación\n- Sistemas Operativos\n- Materias de especialidad: 25 créditos"
    assert depurar(texto)[1] == []
