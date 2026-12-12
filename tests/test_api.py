"""Pruebas de la API: validación, intenciones, registro en SQLite, valoraciones y panel."""
import uuid

import pytest

llamadas: list = []
from fastapi.testclient import TestClient


@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    from app import config, main
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "prueba.sqlite3")
    monkeypatch.setattr(config, "ADMIN_TOKEN", "secreto")
    monkeypatch.setattr(config, "RATE_LIMIT_PER_MIN", 1000)
    main._ventanas.clear()

    async def falso_responder(historial, forzar=None):   # sin Ollama: eco del contexto recibido
        llamadas.append(forzar)
        return {"respuesta": f"Recibí {len(historial)} mensajes de contexto.",
                "herramientas": [{"nombre": "consultar_reticula", "argumentos": {"semestre": 5}, "resultado": {}}]}
    llamadas.clear()
    monkeypatch.setattr(main, "responder", falso_responder)
    with TestClient(main.app) as c:
        yield c


def _sid():
    return str(uuid.uuid4())


def _chat(c, sid, *textos):
    msgs = []
    for i, t in enumerate(textos):
        msgs.append({"role": "user" if i % 2 == 0 else "assistant", "content": t})
    return c.post("/api/chat", json={"session_id": sid, "messages": msgs})


def test_saludo_sin_modelo(cliente):
    r = _chat(cliente, _sid(), "hola").json()
    assert r["intencion"] == "saludo" and r["herramientas"] == [] and not r["fin"]


def test_consulta_usa_modelo_y_conserva_contexto(cliente):
    r = _chat(cliente, _sid(), "¿Qué hay en 6.º?", "Lenguajes y Autómatas I…", "¿y en el siguiente?").json()
    assert r["intencion"] == "consulta" and "3 mensajes" in r["respuesta"]


def test_despedida_cierra_sesion(cliente):
    sid = _sid()
    assert _chat(cliente, sid, "gracias, eso es todo").json()["fin"] is True
    res = cliente.get("/api/admin/resumen", headers={"X-Admin-Token": "secreto"}).json()["resumen"]
    assert res["sesiones_cerradas"] == 1


@pytest.mark.parametrize("cuerpo, campo", [
    ({"session_id": "no-es-uuid", "messages": [{"role": "user", "content": "hola"}]}, "session_id"),
    ({"session_id": str(uuid.uuid4()), "messages": [{"role": "user", "content": "   "}]}, "messages"),
    ({"session_id": str(uuid.uuid4()), "messages": [{"role": "user", "content": "x" * 1600}]}, "messages"),
    ({"session_id": str(uuid.uuid4()), "messages": [{"role": "assistant", "content": "hola"}]}, "messages"),
])
def test_validacion_de_entrada(cliente, cuerpo, campo):
    r = cliente.post("/api/chat", json=cuerpo)
    assert r.status_code == 422 and r.json()["campo"] == campo and isinstance(r.json()["detail"], str)


def test_registro_y_valoracion(cliente):
    sid = _sid()
    r = _chat(cliente, sid, "¿Qué hay en 5.º?").json()
    assert cliente.post("/api/feedback", json={"session_id": sid, "mensaje_id": r["mensaje_id"], "valor": 1}).is_success
    # otra sesión no puede valorar esa respuesta
    otra = cliente.post("/api/feedback", json={"session_id": _sid(), "mensaje_id": r["mensaje_id"], "valor": -1})
    assert otra.status_code == 404
    datos = cliente.get("/api/admin/resumen", headers={"X-Admin-Token": "secreto"}).json()
    assert datos["resumen"]["preguntas"] == 1 and datos["resumen"]["valoraciones"]["utiles"] == 1
    assert datos["resumen"]["por_herramienta"] == {"consultar_reticula": 1}
    turnos = datos["sesiones"][0]["conversacion"]
    assert [t["rol"] for t in turnos] == ["user", "assistant"] and turnos[1]["valor"] == 1


def test_panel_requiere_token(cliente):
    assert cliente.get("/api/admin/resumen").status_code == 401
    assert cliente.get("/api/admin/resumen", headers={"X-Admin-Token": "otro"}).status_code == 401
    csv = cliente.get("/api/admin/export.csv", headers={"X-Admin-Token": "secreto"})
    assert csv.is_success and csv.text.startswith("id,sesion_id")


def test_paginas(cliente):
    assert cliente.get("/").is_success and cliente.get("/admin").is_success and cliente.get("/api/reticula").is_success


def test_aclaracion_de_materia_sin_modelo(cliente):
    r = _chat(cliente, _sid(), "¿Cuántos créditos tiene Cálculo?").json()
    assert r["intencion"] == "aclaracion" and "Vectorial" in r["respuesta"] and llamadas == []


def test_enrutador_elige_la_herramienta(cliente):
    _chat(cliente, _sid(), "Aprobé de 1.º a 6.º semestre y el servicio social, ¿cuánto llevo?")
    assert llamadas[-1] == {"nombre": "calcular_avance",
                            "argumentos": {"semestres_completos": [1, 2, 3, 4, 5, 6], "servicio_social": True}}
    _chat(cliente, _sid(), "¿Qué necesito para la residencia?")
    assert llamadas[-1] is None                                   # sin regla: decide el modelo
