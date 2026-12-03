"""Importador: valida, calcula huella SHA-256, evita duplicados, guarda el original y extrae."""
import io
import os
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

import config
from core import extractor
from core.normalizer import sha256_hex
from database.models import ImportReport


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Importer:
    def __init__(self, conn, own_names=(), own_emails=(), tz_name=config.DEFAULT_TIMEZONE,
                 originals_dir=config.ORIGINALS_DIR):
        self.conn = conn
        self.own_names = list(own_names)
        self.own_emails = list(own_emails)
        self.tz_name = tz_name
        self.originals_dir = Path(originals_dir)

    # ------------------------------------------------------------ entrada
    def import_path(self, path) -> list:
        """Importa un archivo o recorre una carpeta completa."""
        path = Path(path)
        reports = []
        if path.is_dir():
            for root, dirs, files in os.walk(path):
                dirs[:] = sorted(d for d in dirs if not d.startswith("."))
                for f in sorted(files):
                    if not f.startswith("."):
                        reports += self._import_disk_file(Path(root) / f)
        elif path.is_file():
            reports += self._import_disk_file(path)
        else:
            reports.append(ImportReport(name=str(path), status="error", detail="La ruta no existe."))
        return reports

    def _import_disk_file(self, p: Path) -> list:
        try:
            return self.import_file(p.name, p.read_bytes())
        except OSError as e:
            return [ImportReport(name=str(p), status="error", detail=f"No se pudo leer: {e}")]

    def import_file(self, name, data, parent_id=None, member_path=None, depth=0) -> list:
        display = member_path or name
        ext = Path(name).suffix.lower()
        sha = sha256_hex(data)
        row = self.conn.execute("SELECT id,status,imported_at FROM sources WHERE sha256=?", (sha,)).fetchone()
        if row and row["status"] != "error":
            return [ImportReport(name=display, status="duplicado", sha=sha,
                                 detail=f"Ya importado el {row['imported_at'][:10]}.")]
        if row:  # intento previo fallido: se reintenta
            self.conn.execute("DELETE FROM sources WHERE id=?", (row["id"],))
            self.conn.commit()
        if ext == ".zip":
            return self._import_zip(name, data, sha, parent_id, display, depth)
        if ext in config.MEDIA_EXT:
            return [ImportReport(name=display, status="omitido", sha=sha,
                                 detail="Multimedia no importada (por diseño).")]
        if ext not in config.TEXT_EXT:
            msg = ("Formato previsto para una etapa posterior." if ext in config.LATER_EXT
                   else f"Formato no soportado ({ext or 'sin extensión'}).")
            return [ImportReport(name=display, status="omitido", sha=sha, detail=msg)]

        stored = self._store_original(sha, ext, data)
        sid = self._insert_source(sha, name, member_path, parent_id, ext[1:], len(data), stored, "procesando")
        report = ImportReport(name=display, status="importado", fmt=ext[1:], sha=sha)
        try:
            origin, convs = extractor.parse_file(name, data, self.own_names, self.own_emails, self.tz_name)
            report.origin = origin
            self._store_parsed(sid, convs, report)
            self.conn.execute("UPDATE sources SET status='ok', origin=? WHERE id=?", (origin, sid))
            self.conn.commit()
            self._log(sid, "info", f"{report.messages} mensajes nuevos, {report.duplicates} duplicados.")
        except Exception as e:  # un archivo defectuoso nunca detiene el lote
            self.conn.rollback()
            self.conn.execute("UPDATE sources SET status='error', error=? WHERE id=?", (str(e)[:500], sid))
            self.conn.commit()
            report.status, report.detail = "error", str(e)
        return [report]

    # ---------------------------------------------------------------- ZIP
    def _import_zip(self, name, data, sha, parent_id, display, depth) -> list:
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as e:
            sid = self._insert_source(sha, name, display, parent_id, "zip", len(data), None, "error")
            self.conn.execute("UPDATE sources SET error=? WHERE id=?", (str(e), sid))
            self.conn.commit()
            return [ImportReport(name=display, status="error", fmt="zip", sha=sha, detail=f"ZIP inválido: {e}")]
        sid = self._insert_source(sha, name, display, parent_id, "zip", len(data), None, "contenedor")
        container = ImportReport(name=display, status="contenedor", fmt="zip", sha=sha)
        reports = []
        for info in zf.infolist():
            if info.is_dir():
                continue
            p = PurePosixPath(info.filename)
            if "__MACOSX" in p.parts or p.name.startswith("."):
                continue
            if p.is_absolute() or ".." in p.parts:
                container.warnings.append(f"Ruta insegura omitida: {info.filename}")
                continue
            ext = p.suffix.lower()
            if ext in config.MEDIA_EXT:
                container.omitted["multimedia"] = container.omitted.get("multimedia", 0) + 1
                continue
            if info.file_size > config.MAX_MEMBER_BYTES:
                container.warnings.append(f"Archivo demasiado grande omitido: {info.filename}")
                continue
            if ext == ".zip" and depth >= config.MAX_ZIP_DEPTH:
                container.warnings.append(f"ZIP anidado omitido: {info.filename}")
                continue
            try:
                member = zf.read(info)
            except Exception as e:
                reports.append(ImportReport(name=f"{display}/{info.filename}", status="error", detail=str(e)))
                continue
            reports += self.import_file(p.name, member, parent_id=sid,
                                        member_path=f"{display}/{info.filename}", depth=depth + 1)
        self.conn.execute("UPDATE sources SET status='ok' WHERE id=?", (sid,))
        self.conn.commit()
        return [container] + reports

    # ------------------------------------------------------------ guardado
    def _store_original(self, sha, ext, data) -> str:
        path = self.originals_dir / sha[:2] / f"{sha}{ext}"
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            try:
                os.chmod(path, 0o444)  # los originales no se modifican
            except OSError:
                pass
        return str(path)

    def _insert_source(self, sha, name, member_path, parent_id, fmt, size, stored, status) -> int:
        cur = self.conn.execute(
            "INSERT INTO sources(sha256,original_name,member_path,parent_id,fmt,size_bytes,stored_path,imported_at,status) "
            "VALUES(?,?,?,?,?,?,?,?,?)", (sha, name, member_path, parent_id, fmt, size, stored, _now(), status))
        self.conn.commit()
        return cur.lastrowid

    def _store_parsed(self, sid, convs, report: ImportReport) -> None:
        cur = self.conn.cursor()
        for pc in convs:
            for k, v in pc.omitted.items():
                report.omitted[k] = report.omitted.get(k, 0) + v
            report.warnings += pc.warnings
            cur.execute("INSERT INTO conversations(source_id,platform,ext_id,title,created_at,updated_at) "
                        "VALUES(?,?,?,?,?,?)", (sid, pc.platform, pc.ext_id, pc.title, pc.created_at, pc.updated_at))
            cid, new = cur.lastrowid, 0
            for seq, m in enumerate(pc.messages):
                cur.execute(
                    "INSERT OR IGNORE INTO messages(source_id,conversation_id,seq,speaker,author_label,sent_at,"
                    "sent_at_raw,text,kind,modality,on_active_branch,ext_id,dedupe_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (sid, cid, seq, m.speaker, m.author_label, m.sent_at, m.sent_at_raw, m.text, m.kind,
                     m.modality, m.on_active_branch, m.ext_id, m.dedupe_key))
                if cur.rowcount:
                    new += 1
                    report.messages += 1
                    if not m.on_active_branch:
                        report.off_branch += 1
                else:
                    report.duplicates += 1
            if new:
                report.conversations += 1
            else:
                cur.execute("DELETE FROM conversations WHERE id=?", (cid,))

    def _log(self, sid, level, message) -> None:
        self.conn.execute("INSERT INTO import_log(source_id,at,level,message) VALUES(?,?,?,?)",
                          (sid, _now(), level, message))
        self.conn.commit()


# ----------------------------------------------------------------- borrado

def delete_source(conn, source_id: int) -> int:
    """Borra un archivo, sus hijos (si es ZIP), el original guardado y todos sus datos derivados."""
    ids = [source_id] + [r[0] for r in conn.execute("SELECT id FROM sources WHERE parent_id=?", (source_id,))]
    for sid in ids:
        row = conn.execute("SELECT stored_path FROM sources WHERE id=?", (sid,)).fetchone()
        if row and row["stored_path"]:
            try:
                p = Path(row["stored_path"])
                os.chmod(p, 0o666)
                p.unlink()
            except OSError:
                pass
    conn.execute("DELETE FROM sources WHERE id=?", (source_id,))
    # acontecimientos automáticos que se quedaron sin ninguna fuente
    conn.execute("DELETE FROM events WHERE origin='regla' AND id NOT IN (SELECT event_id FROM event_sources)")
    conn.commit()
    return len(ids)
