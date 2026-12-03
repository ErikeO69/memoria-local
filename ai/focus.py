"""Modo enfoque: libera CPU para las IAs SIN cerrar nada y SOLO con tu permiso.

- Baja la prioridad de las apps que elijas (reversible) y, si lo permites, las PAUSA (se reanudan solas).
- Nunca toca procesos del sistema, a MEMORIA ni a Ollama (a Ollama le sube la prioridad).
- Los navegadores solo pueden bajar de prioridad: pausarlos congelaría la pantalla desde la que controlas todo.
- Todo se restaura al terminar la tarea, con el botón «Restaurar», al abrir la app, o al vencer el plazo de seguridad.
"""
import json
import os
import time
from collections import defaultdict
from pathlib import Path

PROTECTED = {n.lower() for n in """
system idle process,system,registry,smss.exe,csrss.exe,wininit.exe,winlogon.exe,services.exe,lsass.exe,svchost.exe,
dwm.exe,explorer.exe,fontdrvhost.exe,taskmgr.exe,sihost.exe,ctfmon.exe,searchhost.exe,startmenuexperiencehost.exe,
shellexperiencehost.exe,msmpeng.exe,securityhealthservice.exe,audiodg.exe,wudfhost.exe,conhost.exe,cmd.exe,
powershell.exe,pwsh.exe,windowsterminal.exe,python.exe,pythonw.exe,streamlit.exe,systemd,init,kthreadd
""".replace("\n", "").split(",")}
BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "chrome", "chromium",
            "firefox", "brave", "opera", "vivaldi", "msedgewebview2.exe"}


def _ps(ps):
    if ps is not None:
        return ps
    import psutil
    return psutil


def _is_ollama(name: str) -> bool:
    return "ollama" in name.lower()


def is_protected(name: str) -> bool:
    n = (name or "").lower()
    return n in PROTECTED or _is_ollama(n) or n.startswith("ollama")


def scan(ps=None, sample: float = 0.5, top: int = 20) -> list:
    """Apps agrupadas por nombre, de mayor a menor uso de RAM. Sin tocar nada."""
    ps = _ps(ps)
    procs = list(ps.process_iter(["pid", "name"]))
    for p in procs:
        try:
            p.cpu_percent(None)
        except Exception:
            pass
    time.sleep(sample)
    groups = defaultdict(lambda: {"procesos": 0, "ram_mb": 0.0, "cpu_pct": 0.0})
    me = os.getpid()
    for p in procs:
        try:
            name = p.info.get("name") or ""
            if p.info["pid"] in (0, me) or not name or "idle" in name.lower():
                continue
            g = groups[name]
            g["procesos"] += 1
            g["ram_mb"] += p.memory_info().rss / 2**20
            g["cpu_pct"] += p.cpu_percent(None) / (ps.cpu_count() or 1)
        except Exception:
            continue
    rows = [{"nombre": n, "procesos": g["procesos"], "ram_mb": round(g["ram_mb"]), "cpu_pct": round(g["cpu_pct"], 1),
             "protegido": is_protected(n), "navegador": n.lower() in BROWSERS} for n, g in groups.items()]
    rows.sort(key=lambda r: -r["ram_mb"])
    return rows[:top]


def apply(profile: dict, ps=None, state_path=None, max_minutes: int = 240) -> dict:
    """profile = {"lower": [nombres], "pause": [nombres]}. Devuelve {"applied": [...], "skipped": [(nombre, motivo)]}."""
    state_path = Path(state_path)
    try:
        ps = _ps(ps)
    except ImportError:
        return {"applied": [], "skipped": [("*", "psutil no está instalado")]}
    below = getattr(ps, "BELOW_NORMAL_PRIORITY_CLASS", 10)
    above = getattr(ps, "ABOVE_NORMAL_PRIORITY_CLASS", -5)
    lower = {n.lower() for n in profile.get("lower", [])}
    pause = {n.lower() for n in profile.get("pause", [])}
    entries, applied, skipped, me = [], [], [], os.getpid()
    for p in ps.process_iter(["pid", "name"]):
        try:
            name = p.info.get("name") or ""
            low = name.lower()
            if p.info["pid"] == me:
                continue
            if _is_ollama(low):                                   # IA: más prioridad
                orig = p.nice()
                p.nice(above)
                entries.append({"pid": p.pid, "name": name, "ctime": p.create_time(), "action": "boost", "orig": orig})
                continue
            if low not in lower and low not in pause:
                continue
            if is_protected(low):
                skipped.append((name, "protegida"))
                continue
            action = "pause" if low in pause else "lower"
            if action == "pause" and low in BROWSERS:
                action = "lower"
                skipped.append((name, "los navegadores solo bajan de prioridad (no se pausan)"))
            orig = p.nice()
            if action == "pause":
                p.suspend()
            else:
                p.nice(below)
            entries.append({"pid": p.pid, "name": name, "ctime": p.create_time(), "action": action, "orig": orig})
            applied.append(f"{name} ({action})")
        except Exception as e:                                     # sin permiso o ya terminó: se omite
            skipped.append((p.info.get("name") if hasattr(p, "info") else "?", f"sin permiso o terminó ({type(e).__name__})"))
    if entries:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps({"deadline": time.time() + max_minutes * 60, "entries": entries}), encoding="utf-8")
    return {"applied": sorted(set(applied)), "skipped": skipped}


def restore(ps=None, state_path=None) -> int:
    """Reanuda y devuelve la prioridad original. Ignora PIDs reutilizados por otro programa."""
    state_path = Path(state_path)
    if not state_path.exists():
        return 0
    try:
        ps = _ps(ps)
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (ImportError, ValueError):
        return 0
    n = 0
    for e in state.get("entries", []):
        try:
            p = ps.Process(e["pid"])
            if abs(p.create_time() - e["ctime"]) > 1.0:           # otro proceso con el mismo PID
                continue
            if e["action"] == "pause":
                p.resume()
            p.nice(e["orig"])
            n += 1
        except Exception:
            continue
    state_path.unlink(missing_ok=True)
    return n


def has_state(state_path) -> bool:
    return Path(state_path).exists()


def restore_if_stale(job_running: bool, ps=None, state_path=None) -> int:
    """Al abrir la app: si quedó algo aplicado y no hay una tarea en curso (o venció el plazo), restaura."""
    state_path = Path(state_path)
    if not state_path.exists():
        return 0
    try:
        deadline = json.loads(state_path.read_text(encoding="utf-8")).get("deadline", 0)
    except ValueError:
        deadline = 0
    if job_running and time.time() < deadline:
        return 0
    return restore(ps, state_path)
