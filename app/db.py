"""Registro de conversaciones en SQLite (anónimo).

Se guarda: sesión (UUID aleatorio generado por el navegador), mensajes, intención
detectada, herramientas usadas, tiempo de respuesta, errores y valoraciones.
NO se guarda la IP: sólo un hash con sal para contar visitantes distintos.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import sqlite3
import threading
from datetime import datetime, timezone

from . import config

_lock = threading.Lock()

ESQUEMA = """
CREATE TABLE IF NOT EXISTS sesiones (
    id          TEXT PRIMARY KEY,
    creada      TEXT NOT NULL,
    visitante   TEXT,
    cerrada     INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS mensajes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    sesion_id    TEXT NOT NULL REFERENCES sesiones(id),
    ts           TEXT NOT NULL,
    rol          TEXT NOT NULL CHECK (rol IN ('user', 'assistant')),
    contenido    TEXT NOT NULL,
    intencion    TEXT,
    herramientas TEXT,
    latencia_ms  INTEGER,
    modelo       TEXT,
    error        TEXT
);
CREATE TABLE IF NOT EXISTS valoraciones (
    mensaje_id   INTEGER PRIMARY KEY REFERENCES mensajes(id),
    valor        INTEGER NOT NULL CHECK (valor IN (-1, 1)),
    ts           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_mensajes_sesion ON mensajes(sesion_id, id);
"""


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _conectar() -> sqlite3.Connection:
    con = sqlite3.connect(config.DB_PATH, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    return con


def iniciar() -> None:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _lock, _conectar() as con:
        con.executescript(ESQUEMA)


def hash_visitante(ip: str) -> str:
    return hashlib.sha256(f"{config.HASH_SALT}:{ip}".encode()).hexdigest()[:16]


def asegurar_sesion(sesion_id: str, visitante: str) -> None:
    with _lock, _conectar() as con:
        con.execute("INSERT OR IGNORE INTO sesiones (id, creada, visitante) VALUES (?, ?, ?)",
                    (sesion_id, _ahora(), visitante))


def guardar_mensaje(sesion_id: str, rol: str, contenido: str, *, intencion: str | None = None,
                    herramientas: list | None = None, latencia_ms: int | None = None,
                    modelo: str | None = None, error: str | None = None) -> int:
    with _lock, _conectar() as con:
        cur = con.execute(
            "INSERT INTO mensajes (sesion_id, ts, rol, contenido, intencion, herramientas, latencia_ms, modelo, error) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (sesion_id, _ahora(), rol, contenido, intencion,
             json.dumps(herramientas, ensure_ascii=False) if herramientas else None,
             latencia_ms, modelo, error))
        return int(cur.lastrowid)


def cerrar_sesion(sesion_id: str) -> None:
    with _lock, _conectar() as con:
        con.execute("UPDATE sesiones SET cerrada = 1 WHERE id = ?", (sesion_id,))


def valorar(mensaje_id: int, sesion_id: str, valor: int) -> bool:
    """Sólo se puede valorar una respuesta del asistente de la propia sesión."""
    with _lock, _conectar() as con:
        fila = con.execute("SELECT 1 FROM mensajes WHERE id = ? AND sesion_id = ? AND rol = 'assistant'",
                           (mensaje_id, sesion_id)).fetchone()
        if not fila:
            return False
        con.execute("INSERT INTO valoraciones (mensaje_id, valor, ts) VALUES (?, ?, ?) "
                    "ON CONFLICT(mensaje_id) DO UPDATE SET valor = excluded.valor, ts = excluded.ts",
                    (mensaje_id, valor, _ahora()))
        return True


# ------------------------------------------------------------------ consultas
def resumen() -> dict:
    with _lock, _conectar() as con:
        q = lambda sql, *a: con.execute(sql, a).fetchall()
        uno = lambda sql, *a: con.execute(sql, a).fetchone()[0]
        herramientas: dict[str, int] = {}
        for (h,) in q("SELECT herramientas FROM mensajes WHERE herramientas IS NOT NULL"):
            for item in json.loads(h):
                herramientas[item["nombre"]] = herramientas.get(item["nombre"], 0) + 1
        return {
            "sesiones": uno("SELECT COUNT(*) FROM sesiones"),
            "sesiones_cerradas": uno("SELECT COUNT(*) FROM sesiones WHERE cerrada = 1"),
            "visitantes": uno("SELECT COUNT(DISTINCT visitante) FROM sesiones"),
            "preguntas": uno("SELECT COUNT(*) FROM mensajes WHERE rol = 'user'"),
            "respuestas": uno("SELECT COUNT(*) FROM mensajes WHERE rol = 'assistant'"),
            "errores": uno("SELECT COUNT(*) FROM mensajes WHERE error IS NOT NULL"),
            "latencia_promedio_ms": uno("SELECT CAST(AVG(latencia_ms) AS INTEGER) FROM mensajes "
                                        "WHERE latencia_ms IS NOT NULL AND intencion = 'consulta'"),
            "por_intencion": {r[0]: r[1] for r in q(
                "SELECT intencion, COUNT(*) FROM mensajes WHERE rol = 'assistant' GROUP BY intencion ORDER BY 2 DESC")},
            "por_herramienta": dict(sorted(herramientas.items(), key=lambda kv: -kv[1])),
            "valoraciones": {"utiles": uno("SELECT COUNT(*) FROM valoraciones WHERE valor = 1"),
                             "no_utiles": uno("SELECT COUNT(*) FROM valoraciones WHERE valor = -1")},
        }


def ultimas_sesiones(limite: int = 30) -> list[dict]:
    with _lock, _conectar() as con:
        sesiones = con.execute(
            "SELECT s.id, s.creada, s.cerrada, COUNT(m.id) AS mensajes FROM sesiones s "
            "LEFT JOIN mensajes m ON m.sesion_id = s.id GROUP BY s.id ORDER BY s.creada DESC LIMIT ?",
            (limite,)).fetchall()
        salida = []
        for s in sesiones:
            msgs = con.execute(
                "SELECT m.id, m.ts, m.rol, m.contenido, m.intencion, m.herramientas, m.latencia_ms, m.error, v.valor "
                "FROM mensajes m LEFT JOIN valoraciones v ON v.mensaje_id = m.id "
                "WHERE m.sesion_id = ? ORDER BY m.id", (s["id"],)).fetchall()
            salida.append({**dict(s), "conversacion": [
                {**dict(m), "herramientas": [h["nombre"] for h in json.loads(m["herramientas"])]
                 if m["herramientas"] else []} for m in msgs]})
        return salida


def exportar_csv() -> str:
    with _lock, _conectar() as con:
        filas = con.execute(
            "SELECT m.id, m.sesion_id, m.ts, m.rol, m.contenido, m.intencion, m.herramientas, m.latencia_ms, "
            "m.error, v.valor AS valoracion FROM mensajes m LEFT JOIN valoraciones v ON v.mensaje_id = m.id "
            "ORDER BY m.id").fetchall()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "sesion_id", "ts", "rol", "contenido", "intencion", "herramientas", "latencia_ms",
                "error", "valoracion"])
    w.writerows([tuple(f) for f in filas])
    return buf.getvalue()
