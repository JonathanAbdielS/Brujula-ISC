"""Migración de la base de la v2 y datos de monitoreo."""
import json
import sqlite3

import pytest

from app import config, db


@pytest.mark.parametrize("ua, esperado", [
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile Safari/604.1", ("Celular", "iOS", "Safari")),
    ("Mozilla/5.0 (Linux; Android 14; SM-A546E) Chrome/120 Mobile Safari/537.36", ("Celular", "Android", "Chrome")),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120 Safari/537.36 Edg/120", ("Computadora", "Windows", "Edge")),
    ("Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) Safari", ("Tableta", "iOS", "Safari")),
    ("python-httpx/0.27", ("Script o bot", "—", "—")),
])
def test_plataforma(ua, esperado):
    p = db.plataforma(ua)
    assert (p["dispositivo"], p["sistema"], p["navegador"]) == esperado


def test_tema():
    assert db.tema_de("saludo", []) == "Cortesía y ayuda"
    assert db.tema_de("consulta", [{"nombre": "buscar_en_programas"}]) == "Contenido de materias"
    assert db.tema_de("consulta", []) == "Trámites y dudas generales"


def test_migra_base_de_la_v2_sin_perder_datos(tmp_path, monkeypatch):
    ruta = tmp_path / "v2.sqlite3"
    con = sqlite3.connect(ruta)
    con.executescript("""
        CREATE TABLE sesiones (id TEXT PRIMARY KEY, creada TEXT NOT NULL, visitante TEXT, cerrada INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE mensajes (id INTEGER PRIMARY KEY AUTOINCREMENT, sesion_id TEXT NOT NULL, ts TEXT NOT NULL,
            rol TEXT NOT NULL, contenido TEXT NOT NULL, intencion TEXT, herramientas TEXT, latencia_ms INTEGER,
            modelo TEXT, error TEXT);
        CREATE TABLE valoraciones (mensaje_id INTEGER PRIMARY KEY, valor INTEGER NOT NULL, ts TEXT NOT NULL);
        INSERT INTO sesiones VALUES ('s1', '2026-12-09T20:00:00+00:00', 'v', 0);
        INSERT INTO mensajes (sesion_id, ts, rol, contenido, intencion, herramientas)
            VALUES ('s1', '2026-12-09T20:00:05+00:00', 'assistant', 'ok', 'consulta', '[{"nombre": "calcular_avance"}]');
    """)
    con.commit()
    con.close()
    monkeypatch.setattr(config, "DB_PATH", ruta)
    db.iniciar()
    db.iniciar()                                   # dos veces: la migración es idempotente
    res = db.resumen()
    assert res["respuestas"] == 1 and res["por_tema"] == {"Avance de créditos": 1}
    assert len(res["por_dia"]) == 14 and len(res["por_hora"]) == 24


def test_no_guarda_resultados_pesados_de_herramientas(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "x.sqlite3")
    db.iniciar()
    db.asegurar_sesion("s", "v", "python-httpx")
    mid = db.guardar_mensaje("s", "assistant", "r", intencion="consulta",
                             herramientas=[{"nombre": "buscar_en_programas", "argumentos": {"consulta": "x"},
                                            "resultado": {"fragmentos": ["texto largo"] * 50}}])
    con = sqlite3.connect(tmp_path / "x.sqlite3")
    guardado = json.loads(con.execute("SELECT herramientas FROM mensajes WHERE id = ?", (mid,)).fetchone()[0])
    assert guardado == [{"nombre": "buscar_en_programas", "argumentos": {"consulta": "x"}}]
