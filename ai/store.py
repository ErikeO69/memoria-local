"""ai.db: opiniones, relaciones propuestas y trabajos de la IA. Separado de tus hechos."""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from ai.resources import pid_alive
from core.timeline import AI_SUGGESTION

SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_judgments (
    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, subject_key TEXT NOT NULL, model TEXT NOT NULL,
    prompt_version TEXT NOT NULL, input_hash TEXT NOT NULL, output_json TEXT, valid INTEGER NOT NULL DEFAULT 0,
    reason TEXT, refs TEXT, tokens_per_s REAL, created_at TEXT NOT NULL,
    UNIQUE (kind, subject_key, model, prompt_version, input_hash));
CREATE TABLE IF NOT EXISTS event_links (
    id INTEGER PRIMARY KEY, event_a INTEGER NOT NULL, event_b INTEGER NOT NULL,
    relation TEXT NOT NULL CHECK (relation IN ('contradice','repite','continua')),
    reason TEXT, quote_a TEXT, quote_b TEXT, message_a INTEGER, message_b INTEGER, model TEXT,
    status TEXT NOT NULL DEFAULT 'propuesta' CHECK (status IN ('propuesta','aceptada','rechazada')),
    created_at TEXT NOT NULL, UNIQUE (event_a, event_b));
CREATE TABLE IF NOT EXISTS ai_jobs (
    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, role TEXT NOT NULL, model TEXT, params TEXT, items TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL, judged INTEGER NOT NULL DEFAULT 0,
    rejected INTEGER NOT NULL DEFAULT 0, errors INTEGER NOT NULL DEFAULT 0, cached INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL, control TEXT NOT NULL DEFAULT '', message TEXT, pid INTEGER, tokens_per_s REAL,
    est_seconds REAL, created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT);
CREATE TABLE IF NOT EXISTS ai_lock (id INTEGER PRIMARY KEY CHECK (id=1), pid INTEGER NOT NULL, since TEXT NOT NULL);
"""
JOB_FIELDS = {"done", "judged", "rejected", "errors", "cached", "status", "control", "message", "pid",
              "tokens_per_s", "started_at", "finished_at", "model"}


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def open_readonly(path) -> sqlite3.Connection:
    """Conexión de SOLO LECTURA a la base principal: la IA no puede modificar tus hechos."""
    conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    return conn


class AIStore:
    def __init__(self, path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False, timeout=30)
        self.conn.row_factory = sqlite3.Row
        if str(path) != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)

    # ---- opiniones (con caché)
    def cached(self, kind, key, model, version, ihash):
        return self.conn.execute("SELECT id, valid, output_json FROM ai_judgments WHERE kind=? AND subject_key=? "
                                 "AND model=? AND prompt_version=? AND input_hash=?",
                                 (kind, key, model, version, ihash)).fetchone()

    def save(self, kind, key, model, version, ihash, out, valid, reason=None, refs=None, tps=None):
        self.conn.execute(
            "INSERT OR REPLACE INTO ai_judgments(kind,subject_key,model,prompt_version,input_hash,output_json,valid,"
            "reason,refs,tokens_per_s,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (kind, key, model, version, ihash, json.dumps(out, ensure_ascii=False) if out else None, int(valid),
             reason, json.dumps(refs) if refs else None, tps, now()))
        self.conn.commit()

    def vocab_verdicts(self, seed) -> dict:
        out = {}
        for r in self.conn.execute("SELECT subject_key, output_json FROM ai_judgments WHERE kind='vocab' AND valid=1 "
                                   "AND subject_key LIKE ? ORDER BY id", (seed + ">%",)):
            out[r["subject_key"].split(">", 1)[1]] = json.loads(r["output_json"])
        return out

    def backup(self, dest_dir):
        dest = Path(dest_dir) / f"ai_respaldo_{datetime.now():%Y%m%d_%H%M%S}.db"
        self.conn.commit()
        self.conn.execute("VACUUM INTO ?", (str(dest),))
        return dest

    def judged_ids(self, kind, model, version) -> set:
        return {r[0] for r in self.conn.execute(
            "SELECT DISTINCT subject_key FROM ai_judgments WHERE kind=? AND model=? AND prompt_version=?",
            (kind, model, version))}

    def event_hints(self, ids) -> dict:
        """Última opinión VÁLIDA por acontecimiento. La sugerencia la decide el código según el tipo."""
        out = {}
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            q = ",".join("?" * len(chunk))
            for r in self.conn.execute(f"SELECT subject_key, output_json, model FROM ai_judgments WHERE kind='evento' "
                                       f"AND valid=1 AND subject_key IN ({q}) ORDER BY id", [str(x) for x in chunk]):
                o = json.loads(r["output_json"])
                out[int(r["subject_key"])] = {"tipo": o["tipo"], "resumen": o["resumen"], "modelo": r["model"],
                                              "sugerencia": AI_SUGGESTION[o["tipo"]], "cita": o.get("cita_literal"),
                                              "mensaje_id": o.get("mensaje_id"), "confianza": o.get("confianza")}
        return out

    # ---- relaciones propuestas
    def add_link(self, a, b, relation, reason, qa, qb, ma, mb, model):
        self.conn.execute("INSERT OR IGNORE INTO event_links(event_a,event_b,relation,reason,quote_a,quote_b,message_a,"
                          "message_b,model,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                          (a, b, relation, reason, qa, qb, ma, mb, model, now()))
        self.conn.commit()

    def links(self, status=None) -> list:
        sql, args = "SELECT * FROM event_links", []
        if status:
            sql, args = sql + " WHERE status=?", [status]
        return [dict(r) for r in self.conn.execute(sql + " ORDER BY id", args)]

    def set_link_status(self, link_id, status):
        self.conn.execute("UPDATE event_links SET status=? WHERE id=?", (status, link_id))
        self.conn.commit()

    # ---- trabajos
    def create_job(self, kind, role, model, params, items, est_seconds) -> int:
        cur = self.conn.execute(
            "INSERT INTO ai_jobs(kind,role,model,params,items,total,status,est_seconds,created_at) "
            "VALUES(?,?,?,?,?,?,'lista',?,?)",
            (kind, role, model, json.dumps(params, ensure_ascii=False), json.dumps(items, ensure_ascii=False),
             len(items), est_seconds, now()))
        self.conn.commit()
        return cur.lastrowid

    def job(self, job_id) -> dict:
        r = self.conn.execute("SELECT * FROM ai_jobs WHERE id=?", (job_id,)).fetchone()
        return dict(r) if r else None

    def jobs(self, limit=15) -> list:
        return [dict(r) for r in self.conn.execute("SELECT * FROM ai_jobs ORDER BY id DESC LIMIT ?", (limit,))]

    def update_job(self, job_id, **fields):
        bad = set(fields) - JOB_FIELDS
        if bad:
            raise ValueError(f"Campos no permitidos: {bad}")
        sets = ",".join(f"{k}=?" for k in fields)
        self.conn.execute(f"UPDATE ai_jobs SET {sets} WHERE id=?", [*fields.values(), job_id])
        self.conn.commit()

    def control(self, job_id) -> str:
        r = self.conn.execute("SELECT control FROM ai_jobs WHERE id=?", (job_id,)).fetchone()
        return r["control"] if r else ""

    def active_job(self):
        """Trabajo en curso cuyo proceso sigue vivo (limpia los que quedaron huérfanos)."""
        for r in self.conn.execute("SELECT * FROM ai_jobs WHERE status='en_curso'").fetchall():
            if pid_alive(r["pid"]):
                return dict(r)
            self.update_job(r["id"], status="error", message="El proceso de IA terminó de forma inesperada.")
        return None

    def avg_tokens_per_s(self, role):
        r = self.conn.execute("SELECT AVG(tokens_per_s) FROM ai_jobs WHERE role=? AND tokens_per_s > 0", (role,)).fetchone()
        return r[0] or None

    # ---- candado de un solo trabajador
    def acquire_lock(self, pid) -> bool:
        row = self.conn.execute("SELECT pid FROM ai_lock").fetchone()
        if row and row["pid"] != pid and pid_alive(row["pid"]):
            return False
        self.conn.execute("INSERT OR REPLACE INTO ai_lock(id,pid,since) VALUES(1,?,?)", (pid, now()))
        self.conn.commit()
        return True

    def release_lock(self, pid):
        self.conn.execute("DELETE FROM ai_lock WHERE pid=?", (pid,))
        self.conn.commit()

    def prune(self, existing_event_ids: set) -> None:
        """Quita opiniones y relaciones de acontecimientos que ya no existen."""
        for r in self.conn.execute("SELECT id, subject_key FROM ai_judgments WHERE kind='evento'").fetchall():
            if int(r["subject_key"]) not in existing_event_ids:
                self.conn.execute("DELETE FROM ai_judgments WHERE id=?", (r["id"],))
        for r in self.conn.execute("SELECT id, event_a, event_b FROM event_links").fetchall():
            if r["event_a"] not in existing_event_ids or r["event_b"] not in existing_event_ids:
                self.conn.execute("DELETE FROM event_links WHERE id=?", (r["id"],))
        self.conn.commit()
