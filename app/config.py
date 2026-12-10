import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")
NUM_CTX = int(os.getenv("NUM_CTX", "12288"))
TEMPERATURE = float(os.getenv("TEMPERATURE", "0.2"))
OLLAMA_TIMEOUT = float(os.getenv("OLLAMA_TIMEOUT", "280"))   # menor que proxy_read_timeout de Nginx (300 s)
NUM_THREAD = int(os.getenv("NUM_THREAD", "0"))                # 0 = lo decide Ollama; en VPS, el número de vCPU
NUM_PREDICT = int(os.getenv("NUM_PREDICT", "350"))            # tope de tokens por respuesta
_ka = os.getenv("OLLAMA_KEEP_ALIVE", "-1")          # -1 = dejar el modelo siempre cargado en RAM
KEEP_ALIVE = int(_ka) if _ka.lstrip("-").isdigit() else _ka

MAX_HISTORY = int(os.getenv("MAX_HISTORY", "12"))          # mensajes previos que se envían al modelo
MAX_MESSAGE_CHARS = int(os.getenv("MAX_MESSAGE_CHARS", "1500"))
MAX_TOOL_STEPS = int(os.getenv("MAX_TOOL_STEPS", "4"))
RATE_LIMIT_PER_MIN = int(os.getenv("RATE_LIMIT_PER_MIN", "12"))

DATA_DIR = BASE_DIR / "data"
DB_PATH = Path(os.getenv("DB_PATH", str(BASE_DIR / "var" / "brujula.sqlite3")))
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")      # vacío = panel de administración desactivado
HASH_SALT = os.getenv("HASH_SALT", "cambia-esta-sal")
TZ = os.getenv("TZ_LOCAL", "America/Mexico_City")   # para agrupar el uso por día y hora

# RAG sobre los programas oficiales
INDEX_DIR = Path(os.getenv("INDEX_DIR", str(BASE_DIR / "var" / "indice")))
PROGRAMAS_DIR = Path(os.getenv("PROGRAMAS_DIR", str(BASE_DIR / "var" / "programas")))
EMBED_MODEL = os.getenv("EMBED_MODEL", "bge-m3")     # vacío = sólo BM25
STATIC_DIR = BASE_DIR / "static"
