"""Conexión SQLite, migraciones, ajustes y respaldo."""
import sqlite3
from datetime import datetime
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def connect(path) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode=WAL")
    migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    for f in sorted(MIGRATIONS_DIR.glob("*.sql")):
        n = int(f.name.split("_")[0])
        if n > version:
            conn.executescript(f.read_text(encoding="utf-8"))
            conn.execute(f"PRAGMA user_version={n}")
            conn.commit()


def get_setting(conn, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn, key: str, value: str) -> None:
    conn.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
    conn.commit()


def split_list(value: str) -> list:
    return [v.strip() for v in value.replace("\n", ",").split(",") if v.strip()]


def backup(conn: sqlite3.Connection, dest_dir) -> Path:
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"memoria_respaldo_{datetime.now():%Y%m%d_%H%M%S}.db"
    conn.commit()
    conn.execute("VACUUM INTO ?", (str(dest),))
    return dest


def stats(conn: sqlite3.Connection) -> dict:
    q = lambda sql: conn.execute(sql).fetchone()[0]
    return {
        "archivos": q("SELECT COUNT(*) FROM sources WHERE status='ok'"),
        "conversaciones": q("SELECT COUNT(*) FROM conversations"),
        "mensajes": q("SELECT COUNT(*) FROM messages"),
        "mensajes_usuario": q("SELECT COUNT(*) FROM messages WHERE speaker='user'"),
    }
