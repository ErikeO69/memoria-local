"""Vigilancia de recursos: RAM libre y carga de CPU de OTRAS aplicaciones (la inferencia propia no cuenta)."""
import os
import sys


def _ram_fallback():
    if sys.platform == "win32":
        import ctypes

        class MS(ctypes.Structure):
            _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                        ("avail", ctypes.c_ulonglong), ("a", ctypes.c_ulonglong), ("b", ctypes.c_ulonglong),
                        ("c", ctypes.c_ulonglong), ("d", ctypes.c_ulonglong), ("e", ctypes.c_ulonglong)]
        m = MS()
        m.l = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.avail / 2**30, m.total / 2**30
    info = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":")
            info[k] = int(v.split()[0]) / 2**20
    return info.get("MemAvailable", 0.0), info.get("MemTotal", 0.0)


def snapshot() -> dict:
    """{'ram_free_gb', 'ram_total_gb', 'cpu_other_pct'} (cpu None si no hay psutil)."""
    try:
        import psutil
        vm = psutil.virtual_memory()
        free, total = vm.available / 2**30, vm.total / 2**30
        cpu = _other_cpu(psutil)
    except ImportError:
        (free, total), cpu = _ram_fallback(), None
    return {"ram_free_gb": round(free, 2), "ram_total_gb": round(total, 2), "cpu_other_pct": cpu}


def _other_cpu(psutil):
    me, total = os.getpid(), 0.0
    for p in psutil.process_iter(["pid", "name"]):
        try:
            if p.info["pid"] == me or "ollama" in (p.info["name"] or "").lower():
                continue
            total += p.cpu_percent(None)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return round(total / (psutil.cpu_count() or 1), 1)


def pid_alive(pid) -> bool:
    if not pid:
        return False
    try:
        import psutil
        return psutil.pid_exists(int(pid))
    except ImportError:
        pass
    if sys.platform == "win32":      # os.kill(pid, 0) MATARÍA el proceso en Windows
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if h:
            ctypes.windll.kernel32.CloseHandle(h)
        return bool(h)
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


class ResourceLow(Exception):
    pass


class ResourceGuard:
    def __init__(self, snapshot_fn=snapshot, min_free_gb=1.5, start_margin_gb=3.0, cpu_limit=90.0, cpu_strikes=3):
        self.snapshot_fn, self.min_free_gb, self.start_margin_gb = snapshot_fn, min_free_gb, start_margin_gb
        self.cpu_limit, self.cpu_strikes, self._strikes = cpu_limit, cpu_strikes, 0

    def can_start(self, model_size_gb: float):
        s = self.snapshot_fn()
        need = model_size_gb + self.start_margin_gb
        if s["ram_free_gb"] < need:
            return False, f"RAM libre insuficiente: {s['ram_free_gb']:.1f} GB (hacen falta {need:.1f} GB)."
        return True, ""

    def check(self):
        """Se llama entre llamadas al modelo. (True, '') o (False, motivo de pausa)."""
        s = self.snapshot_fn()
        if s["ram_free_gb"] < self.min_free_gb:
            return False, f"RAM libre baja: {s['ram_free_gb']:.1f} GB."
        cpu = s.get("cpu_other_pct")
        self._strikes = self._strikes + 1 if (cpu is not None and cpu > self.cpu_limit) else 0
        if self._strikes >= self.cpu_strikes:
            return False, f"Otras aplicaciones saturan la CPU ({cpu:.0f}%)."
        return True, ""
