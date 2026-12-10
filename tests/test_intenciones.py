"""Pruebas del clasificador de intenciones (capa previa al modelo)."""
import pytest

from app.intents import clasificar


@pytest.mark.parametrize("mensaje, intencion", [
    ("hola", "saludo"), ("Hola, buenas tardes", "saludo"), ("qué onda", "saludo"),
    ("gracias!", "agradecimiento"), ("perfecto, gracias", "agradecimiento"),
    ("adiós", "despedida"), ("muchas gracias, eso es todo", "despedida"), ("no gracias", "despedida"),
    ("nada más, gracias", "despedida"), ("bye", "despedida"),
    ("¿qué puedes hacer?", "ayuda"), ("hola, ¿qué puedes hacer?", "ayuda"), ("¿quién eres?", "ayuda"),
])
def test_cortesia(mensaje, intencion):
    assert clasificar(mensaje)["intencion"] == intencion


@pytest.mark.parametrize("mensaje", [
    "gracias, ¿y en 7.º semestre?", "hola, ¿qué materias hay en 5?", "hola quiero saber de la residencia",
    "Me gustan los robots", "¿qué puedes hacer con mis créditos?", "ok", "",
])
def test_consultas_pasan_al_modelo(mensaje):
    assert clasificar(mensaje) is None


def test_despedida_cierra_la_conversacion():
    assert clasificar("eso es todo")["fin"] is True
    assert clasificar("hola")["fin"] is False
