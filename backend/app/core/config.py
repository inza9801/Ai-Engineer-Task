import os
import shutil
from pathlib import Path

from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parents[3]
load_dotenv(BASE_DIR / ".env")

MONGO_URI = os.getenv("MONGO_URI", "mongodb://127.0.0.1:27017/Care_Guide")
MONGO_DB = os.getenv("MONGO_DB", "Care_Guide")
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:3b")
OLLAMA_EMBED_MODEL = os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text:latest")
CHROMA_DIR = Path(os.getenv("CHROMA_DIR", "./storage/Care Guide"))
if not CHROMA_DIR.is_absolute():
    CHROMA_DIR = BASE_DIR / CHROMA_DIR
UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "./storage/uploads"))
if not UPLOAD_DIR.is_absolute():
    UPLOAD_DIR = BASE_DIR / UPLOAD_DIR
CORS_ORIGINS = [item.strip() for item in os.getenv("CORS_ORIGINS", "").split(",") if item.strip()]
APP_ENV = os.getenv("APP_ENV", "development").strip().lower()
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "").strip()
ADMIN_PASSWORD_HASH = os.getenv("ADMIN_PASSWORD_HASH", "").strip()
AUTH_SECRET_KEY = os.getenv("AUTH_SECRET_KEY", "")
AUTH_SESSION_SECONDS = int(os.getenv("AUTH_SESSION_SECONDS", "28800"))
AUTH_COOKIE_SECURE = os.getenv(
    "AUTH_COOKIE_SECURE",
    "true" if APP_ENV == "production" else "false",
).strip().lower() == "true"
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(100 * 1024 * 1024)))


def find_tesseract_command() -> str:
    configured = os.getenv("TESSERACT_CMD", "").strip()
    if configured:
        return configured
    discovered = shutil.which("tesseract")
    if discovered:
        return discovered
    windows_install = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
    if windows_install.is_file():
        return str(windows_install)
    return "tesseract"


TESSERACT_CMD = find_tesseract_command()
