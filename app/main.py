from __future__ import annotations

import asyncio
import hmac
import logging
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from typing import Literal

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import config, db
from .agent import OllamaError, precalentar, responder

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
from .enrutador import enrutar
from .intents import clasificar
from .tools import FUNCIONES, RETICULA

UUID_RE = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"


@asynccontextmanager
async def ciclo(_: FastAPI):
    db.iniciar()
    tarea = asyncio.create_task(precalentar())   # deja el prompt fijo en la caché de Ollama
    yield
    tarea.cancel()


app = FastAPI(title="Brújula ISC", version="2.0.0", lifespan=ciclo,
              description="Chatbot de la carrera ISC del ITCG (FastAPI + Ollama + herramientas)")


@app.exception_handler(RequestValidationError)
async def validacion(_: Request, exc: RequestValidationError):
    """Errores de validación en una frase legible (el frontend la muestra tal cual)."""
    err = exc.errors()[0] if exc.errors() else {}
    campo = ".".join(str(p) for p in err.get("loc", []) if p != "body")
    msg = str(err.get("msg", "Datos inválidos.")).replace("Value error, ", "")
    if campo == "session_id":
        msg = "Identificador de sesión inválido. Recarga la página."
    return JSONResponse(status_code=422, content={"detail": msg, "campo": campo})


# --- modelos de entrada (validación) ----------------------------------------
class Mensaje(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)


class Forzar(BaseModel):
    nombre: str
    argumentos: dict = {}


class ChatIn(BaseModel):
    session_id: str = Field(pattern=UUID_RE)
    messages: list[Mensaje] = Field(min_length=1, max_length=60)
    forzar: Forzar | None = None

    @field_validator("messages")
    @classmethod
    def ultimo_del_usuario(cls, v: list[Mensaje]) -> list[Mensaje]:
        if v[-1].role != "user":
            raise ValueError("El último mensaje debe ser del usuario.")
        if not v[-1].content.strip():
            raise ValueError("El mensaje está vacío.")
        if len(v[-1].content) > config.MAX_MESSAGE_CHARS:
            raise ValueError(f"El mensaje supera {config.MAX_MESSAGE_CHARS} caracteres.")
        return v


class FeedbackIn(BaseModel):
    session_id: str = Field(pattern=UUID_RE)
    mensaje_id: int = Field(gt=0)
    valor: Literal[-1, 1]


class CerrarIn(BaseModel):
    session_id: str = Field(pattern=UUID_RE)


# --- límite de peticiones por IP (en memoria, suficiente para una VPS) -------
_ventanas: dict[str, deque] = defaultdict(deque)


def _ip(request: Request) -> str:
    return (request.headers.get("x-real-ip")
            or request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            or (request.client.host if request.client else "?"))


def _limitar(ip: str) -> None:
    ahora, v = time.monotonic(), _ventanas[ip]
    while v and ahora - v[0] > 60:
        v.popleft()
    if len(v) >= config.RATE_LIMIT_PER_MIN:
        raise HTTPException(429, "Demasiadas preguntas en un minuto. Espera un momento y vuelve a intentar.")
    v.append(ahora)


# --- chat ---------------------------------------------------------------------
@app.post("/api/chat")
async def chat(body: ChatIn, request: Request):
    ip = _ip(request)
    _limitar(ip)
    if body.forzar and body.forzar.nombre not in FUNCIONES:
        raise HTTPException(400, "Herramienta desconocida.")

    pregunta = body.messages[-1].content.strip()
    db.asegurar_sesion(body.session_id, db.hash_visitante(ip), request.headers.get("user-agent", ""))
    db.guardar_mensaje(body.session_id, "user", pregunta)
    inicio = time.perf_counter()

    # 1) capa de intenciones: cortesía y ayuda se responden sin el modelo
    intencion = None if body.forzar else clasificar(pregunta)
    if intencion:
        ms = int((time.perf_counter() - inicio) * 1000)
        mid = db.guardar_mensaje(body.session_id, "assistant", intencion["respuesta"],
                                 intencion=intencion["intencion"], latencia_ms=ms)
        if intencion["fin"]:
            db.cerrar_sesion(body.session_id)
        return {"respuesta": intencion["respuesta"], "herramientas": [], "intencion": intencion["intencion"],
                "fin": intencion["fin"], "mensaje_id": mid}

    # 2) enrutador por reglas: entidades -> herramienta, o aclaración sin modelo
    ruta = None if body.forzar else enrutar(pregunta)
    if ruta and ruta["tipo"] == "aclaracion":
        mid = db.guardar_mensaje(body.session_id, "assistant", ruta["respuesta"], intencion="aclaracion",
                                 latencia_ms=int((time.perf_counter() - inicio) * 1000))
        return {"respuesta": ruta["respuesta"], "herramientas": [], "intencion": "aclaracion", "fin": False,
                "mensaje_id": mid}
    forzar = body.forzar.model_dump() if body.forzar else (
        {"nombre": ruta["herramienta"], "argumentos": ruta["argumentos"]} if ruta else None)

    # 3) consulta: modelo + herramientas, con el historial como contexto
    historial = [{"role": m.role, "content": m.content[: config.MAX_MESSAGE_CHARS]}
                 for m in body.messages[-config.MAX_HISTORY:]]
    try:
        r = await responder(historial, forzar)
    except OllamaError as exc:
        db.guardar_mensaje(body.session_id, "assistant", "", intencion="consulta",
                           latencia_ms=int((time.perf_counter() - inicio) * 1000),
                           modelo=config.OLLAMA_MODEL, error=str(exc)[:500])
        tardo = "Tiempo de espera" in str(exc)
        raise HTTPException(503, "El asistente tardó demasiado en responder. Intenta de nuevo con una pregunta "
                                 "más corta." if tardo else
                                 "El modelo no está disponible en este momento. Intenta de nuevo en un minuto.")

    ms = int((time.perf_counter() - inicio) * 1000)
    mid = db.guardar_mensaje(body.session_id, "assistant", r["respuesta"], intencion="consulta",
                             herramientas=r["herramientas"], latencia_ms=ms, modelo=config.OLLAMA_MODEL)
    return {**r, "intencion": "consulta", "fin": False, "mensaje_id": mid, "latencia_ms": ms}


@app.post("/api/feedback")
def feedback(body: FeedbackIn):
    if not db.valorar(body.mensaje_id, body.session_id, body.valor):
        raise HTTPException(404, "No se encontró esa respuesta en tu conversación.")
    return {"ok": True}


@app.post("/api/cerrar")
def cerrar(body: CerrarIn):
    db.cerrar_sesion(body.session_id)
    return {"ok": True}


@app.get("/api/reticula")
def reticula():
    return RETICULA


@app.get("/api/health")
async def health():
    try:
        async with httpx.AsyncClient(timeout=3) as c:
            tags = (await c.get(f"{config.OLLAMA_URL}/api/tags")).json()
        modelos = [m["name"] for m in tags.get("models", [])]
        return {"ok": True, "modelo": config.OLLAMA_MODEL, "modelo_descargado": config.OLLAMA_MODEL in modelos}
    except Exception:
        return {"ok": False, "modelo": config.OLLAMA_MODEL, "detalle": "Ollama no responde"}


# --- administración (registro de datos) ---------------------------------------
def _admin(x_admin_token: str = Header(default="")) -> None:
    if not config.ADMIN_TOKEN:
        raise HTTPException(404, "Panel desactivado. Define ADMIN_TOKEN en .env.")
    if not hmac.compare_digest(x_admin_token, config.ADMIN_TOKEN):
        raise HTTPException(401, "Token incorrecto.")


@app.get("/api/admin/resumen", dependencies=[Depends(_admin)])
def admin_resumen():
    return {"resumen": db.resumen(), "sesiones": db.ultimas_sesiones(30)}


@app.get("/api/admin/export.csv", dependencies=[Depends(_admin)])
def admin_csv():
    return PlainTextResponse(db.exportar_csv(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": "attachment; filename=brujula-conversaciones.csv"})


# --- páginas ------------------------------------------------------------------
app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")


@app.get("/")
def index():
    return FileResponse(config.STATIC_DIR / "index.html")


@app.get("/admin")
def admin():
    return FileResponse(config.STATIC_DIR / "admin.html")
