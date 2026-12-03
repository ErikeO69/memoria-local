"""Configuración central de MEMORIA. Todo el procesamiento es local."""
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
STORAGE_DIR = BASE_DIR / "storage"
ORIGINALS_DIR = STORAGE_DIR / "originals"
EXTRACTED_DIR = STORAGE_DIR / "extracted"
DB_DIR = STORAGE_DIR / "database"
EXPORTS_DIR = STORAGE_DIR / "exports"
DB_PATH = DB_DIR / "memoria.db"
AI_DB_PATH = DB_DIR / "ai.db"           # opiniones de la IA: separadas de tus hechos
AI_LOG_PATH = STORAGE_DIR / "ai_worker.log"

DEFAULT_TIMEZONE = "America/Mexico_City"  # hora local de los chats de WhatsApp
LONG_PASTE_CHARS = 1500                   # mensajes más largos se marcan como "texto_pegado"
MAX_MEMBER_BYTES = 1024 * 1024 * 1024     # tope por archivo dentro de un ZIP
MAX_ZIP_DEPTH = 2                         # ZIP dentro de ZIP

TEXT_EXT = {".json", ".txt", ".md", ".eml", ".mbox"}   # soportados en este paquete
LATER_EXT = {".csv", ".pdf", ".docx", ".html", ".htm"}  # previstos para etapas posteriores
MEDIA_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".mp4", ".mov", ".avi",
             ".3gp", ".mp3", ".m4a", ".opus", ".ogg", ".wav", ".aac", ".webm", ".webp"}


def ensure_dirs() -> None:
    for d in (ORIGINALS_DIR, EXTRACTED_DIR, DB_DIR, EXPORTS_DIR):
        d.mkdir(parents=True, exist_ok=True)
