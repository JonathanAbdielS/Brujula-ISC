"""Registro de conversaciones en SQLite (anónimo).

Se guarda: sesión (UUID aleatorio generado por el navegador), tipo de dispositivo,
sistema y navegador (del User-Agent), mensajes, intención detectada, tema, herramientas
usadas, tiempo de respuesta, errores y valoraciones.
NO se guarda la IP: sólo un hash con sal para contar visitantes distintos.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import sqlite3
import threading
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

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

# columnas agregadas después de la v2: se crean solas en bases existentes
MIGRACIONES = {
    "sesiones": {"dispositivo": "TEXT", "sistema": "TEXT", "navegador": "TEXT"},
    "mensajes": {"tema": "TEXT"},
}

TEMA_POR_HERRAMIENTA = {
    "consultar_reticula": "Retícula", "calcular_avance": "Avance de créditos",
    "recomendar_especialidad": "Especialidad", "buscar_en_programas": "Contenido de materias",
}


def tema_de(intencion: str | None, herramientas: list | None) -> str:
    if intencion == "aclaracion":
        return "Aclaración de materia"
    if intencion and intencion != "consulta":
        return "Cortesía y ayuda"
    for h in herramientas or []:
        if h.get("nombre") in TEMA_POR_HERRAMIENTA:
            return TEMA_POR_HERRAMIENTA[h["nombre"]]
    return "Trámites y dudas generales"


def plataforma(user_agent: str) -> dict:
    """Clasifica el User-Agent en dispositivo, sistema y navegador (sin guardar el texto completo)."""
    ua = user_agent or ""
    if not ua or re.search(r"python|httpx|curl|wget|bot|spider|playwright|headless", ua, re.I):
        return {"dispositivo": "Script o bot", "sistema": "—", "navegador": "—"}
    if re.search(r"iPad|Tablet|Android(?!.*Mobile)", ua):
        disp = "Tableta"
    elif re.search(r"Mobi|iPhone|Android", ua):
        disp = "Celular"
    else:
        disp = "Computadora"
    so = ("Android" if "Android" in ua else "iOS" if re.search(r"iPhone|iPad", ua) else
          "Windows" if "Windows" in ua else "macOS" if "Mac OS" in ua else "Linux" if "Linux" in ua else "Otro")
    nav = ("Edge" if "Edg/" in ua else "Opera" if "OPR/" in ua else "Samsung Internet" if "SamsungBrowser" in ua
           else "Chrome" if re.search(r"Chrome|CriOS", ua) else "Firefox" if re.search(r"Firefox|FxiOS", ua)
           else "Safari" if "Safari" in ua else "Otro")
    return {"dispositivo": disp, "sistema": so, "navegador": nav}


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
        for tabla, columnas in MIGRACIONES.items():
            existentes = {r["name"] for r in con.execute(f"PRAGMA table_info({tabla})")}
            for col, tipo in columnas.items():
                if col not in existentes:
                    con.execute(f"ALTER TABLE {tabla} ADD COLUMN {col} {tipo}")
        # rellenar el tema de respuestas guardadas antes de esta versión
        for r in con.execute("SELECT id, intencion, herramientas FROM mensajes "
                             "WHERE rol = 'assistant' AND tema IS NULL").fetchall():
            con.execute("UPDATE mensajes SET tema = ? WHERE id = ?",
                        (tema_de(r["intencion"], json.loads(r["herramientas"]) if r["herramientas"] else []), r["id"]))


def hash_visitante(ip: str) -> str:
    return hashlib.sha256(f"{config.HASH_SALT}:{ip}".encode()).hexdigest()[:16]


def asegurar_sesion(sesion_id: str, visitante: str, user_agent: str = "") -> None:
    p = plataforma(user_agent)
    with _lock, _conectar() as con:
        con.execute("INSERT OR IGNORE INTO sesiones (id, creada, visitante, dispositivo, sistema, navegador) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (sesion_id, _ahora(), visitante, p["dispositivo"], p["sistema"], p["navegador"]))


def guardar_mensaje(sesion_id: str, rol: str, contenido: str, *, intencion: str | None = None,
                    herramientas: list | None = None, latencia_ms: int | None = None,
                    modelo: str | None = None, error: str | None = None) -> int:
    # de cada herramienta se guarda nombre y argumentos, no el resultado (los fragmentos del RAG pesan)
    resumen = [{"nombre": h.get("nombre"), "argumentos": h.get("argumentos")} for h in herramientas or []]
    tema = tema_de(intencion, herramientas) if rol == "assistant" else None
    with _lock, _conectar() as con:
        cur = con.execute(
            "INSERT INTO mensajes (sesion_id, ts, rol, contenido, intencion, herramientas, latencia_ms, modelo, error, tema) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (sesion_id, _ahora(), rol, contenido, intencion,
             json.dumps(resumen, ensure_ascii=False) if resumen else None,
             latencia_ms, modelo, error, tema))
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
            "por_tema": {r[0]: r[1] for r in q(
                "SELECT tema, COUNT(*) FROM mensajes WHERE rol = 'assistant' AND tema IS NOT NULL "
                "GROUP BY tema ORDER BY 2 DESC")},
            "por_dispositivo": {r[0]: r[1] for r in q(
                "SELECT COALESCE(dispositivo, 'Sin dato'), COUNT(*) FROM sesiones GROUP BY 1 ORDER BY 2 DESC")},
            "por_sistema": {r[0]: r[1] for r in q(
                "SELECT COALESCE(sistema, 'Sin dato'), COUNT(*) FROM sesiones "
                "WHERE COALESCE(dispositivo, '') != 'Script o bot' GROUP BY 1 ORDER BY 2 DESC")},
            "por_navegador": {r[0]: r[1] for r in q(
                "SELECT COALESCE(navegador, 'Sin dato'), COUNT(*) FROM sesiones "
                "WHERE COALESCE(dispositivo, '') != 'Script o bot' GROUP BY 1 ORDER BY 2 DESC")},
            **_uso_en_el_tiempo([r[0] for r in q("SELECT ts FROM mensajes WHERE rol = 'user'")]),
            "mal_valoradas": [dict(r) for r in q(
                "SELECT p.contenido AS pregunta, m.contenido AS respuesta, m.tema, v.ts FROM valoraciones v "
                "JOIN mensajes m ON m.id = v.mensaje_id "
                "LEFT JOIN mensajes p ON p.id = (SELECT MAX(id) FROM mensajes WHERE sesion_id = m.sesion_id "
                "AND rol = 'user' AND id < m.id) WHERE v.valor = -1 ORDER BY v.ts DESC LIMIT 10")],
        }


def _uso_en_el_tiempo(marcas: list[str], dias: int = 14) -> dict:
    """Preguntas por día (últimos `dias`) y por hora del día, en hora local."""
    zona = ZoneInfo(config.TZ)
    locales = [datetime.fromisoformat(t).astimezone(zona) for t in marcas]
    hoy = datetime.now(zona).date()
    por_fecha = Counter(d.date() for d in locales)
    por_hora = Counter(d.hour for d in locales)
    return {
        "por_dia": [{"fecha": (hoy - timedelta(days=i)).isoformat(), "preguntas": por_fecha.get(hoy - timedelta(days=i), 0)}
                    for i in range(dias - 1, -1, -1)],
        "por_hora": [{"hora": h, "preguntas": por_hora.get(h, 0)} for h in range(24)],
        "zona_horaria": config.TZ,
    }


def ultimas_sesiones(limite: int = 30) -> list[dict]:
    with _lock, _conectar() as con:
        sesiones = con.execute(
            "SELECT s.id, s.creada, s.cerrada, s.dispositivo, s.sistema, s.navegador, COUNT(m.id) AS mensajes "
            "FROM sesiones s "
            "LEFT JOIN mensajes m ON m.sesion_id = s.id GROUP BY s.id ORDER BY s.creada DESC LIMIT ?",
            (limite,)).fetchall()
        salida = []
        for s in sesiones:
            msgs = con.execute(
                "SELECT m.id, m.ts, m.rol, m.contenido, m.intencion, m.tema, m.herramientas, m.latencia_ms, m.error, v.valor "
                "FROM mensajes m LEFT JOIN valoraciones v ON v.mensaje_id = m.id "
                "WHERE m.sesion_id = ? ORDER BY m.id", (s["id"],)).fetchall()
            salida.append({**dict(s), "conversacion": [
                {**dict(m), "herramientas": [h["nombre"] for h in json.loads(m["herramientas"])]
                 if m["herramientas"] else []} for m in msgs]})
        return salida


def exportar_csv() -> str:
    with _lock, _conectar() as con:
        filas = con.execute(
            "SELECT m.id, m.sesion_id, m.ts, m.rol, m.contenido, m.intencion, m.tema, m.herramientas, m.latencia_ms, "
            "m.error, v.valor AS valoracion, s.dispositivo, s.sistema, s.navegador FROM mensajes m "
            "LEFT JOIN valoraciones v ON v.mensaje_id = m.id LEFT JOIN sesiones s ON s.id = m.sesion_id "
            "ORDER BY m.id").fetchall()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "sesion_id", "ts", "rol", "contenido", "intencion", "tema", "herramientas", "latencia_ms",
                "error", "valoracion", "dispositivo", "sistema", "navegador"])
    w.writerows([tuple(f) for f in filas])
    return buf.getvalue()
