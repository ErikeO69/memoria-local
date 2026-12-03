import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from ai import focus


class FakeProc:
    def __init__(self, pid, name, ctime=100.0, nice=8, rss=100 * 2**20):
        self.pid, self.info, self._ctime, self._nice, self.rss = pid, {"pid": pid, "name": name}, ctime, nice, rss
        self.suspended = False

    def nice(self, value=None):
        if value is None:
            return self._nice
        self._nice = value

    def create_time(self):
        return self._ctime

    def suspend(self):
        self.suspended = True

    def resume(self):
        self.suspended = False

    def cpu_percent(self, interval=None):
        return 12.0

    def memory_info(self):
        class M:
            pass
        m = M()
        m.rss = self.rss
        return m


class FakePsutil:
    BELOW_NORMAL_PRIORITY_CLASS, ABOVE_NORMAL_PRIORITY_CLASS = 16384, 32768

    def __init__(self, procs):
        self.procs = {p.pid: p for p in procs}

    def process_iter(self, attrs=None):
        return list(self.procs.values())

    def Process(self, pid):
        if pid not in self.procs:
            raise KeyError(pid)
        return self.procs[pid]

    @staticmethod
    def cpu_count():
        return 12


def world():
    return FakePsutil([FakeProc(10, "Steam.exe"), FakeProc(11, "OneDrive.exe"), FakeProc(12, "chrome.exe", rss=900 * 2**20),
                       FakeProc(13, "chrome.exe", rss=500 * 2**20), FakeProc(14, "ollama.exe"),
                       FakeProc(15, "lsass.exe"), FakeProc(16, "Code.exe"), FakeProc(os.getpid(), "python.exe")])


class TestFocus(unittest.TestCase):
    def setUp(self):
        self.state = Path(tempfile.mkdtemp()) / "focus.json"
        self.ps = world()

    def test_scan_groups_by_app_and_flags_protected_and_browsers(self):
        rows = {r["nombre"]: r for r in focus.scan(self.ps, sample=0)}
        self.assertEqual(rows["chrome.exe"]["procesos"], 2)
        self.assertEqual(rows["chrome.exe"]["ram_mb"], 1400)
        self.assertTrue(rows["chrome.exe"]["navegador"] and rows["lsass.exe"]["protegido"] and rows["ollama.exe"]["protegido"])
        self.assertNotIn("System Idle Process", rows)

    def test_lower_pause_boost_and_restore(self):
        r = focus.apply({"lower": ["chrome.exe", "OneDrive.exe"], "pause": ["Steam.exe"]}, self.ps, self.state)
        p = self.ps.procs
        self.assertEqual((p[10].suspended, p[10].nice()), (True, 8))   # pausada, prioridad intacta
        self.assertEqual((p[11].nice(), p[12].nice(), p[13].nice()), (16384, 16384, 16384))
        self.assertEqual(p[14].nice(), 32768)                                              # Ollama sube
        self.assertEqual(p[16].nice(), 8)                                                  # lo no elegido no se toca
        self.assertTrue(self.state.exists())
        self.assertEqual(focus.restore(self.ps, self.state), 5)
        self.assertEqual((p[10].suspended, p[11].nice(), p[12].nice(), p[14].nice()), (False, 8, 8, 8))
        self.assertFalse(self.state.exists())

    def test_browsers_never_paused_and_protected_never_touched(self):
        r = focus.apply({"pause": ["chrome.exe", "lsass.exe", "python.exe", "ollama.exe"], "lower": []}, self.ps, self.state)
        p = self.ps.procs
        self.assertFalse(p[12].suspended or p[13].suspended or p[15].suspended)
        self.assertEqual(p[12].nice(), 16384)                      # el navegador solo baja de prioridad
        self.assertEqual(p[15].nice(), 8)
        self.assertEqual(p[os.getpid()].nice(), 8)
        reasons = " ".join(m for _, m in r["skipped"])
        self.assertIn("navegadores", reasons)
        self.assertIn("protegida", reasons)

    def test_restore_ignores_reused_pid(self):
        focus.apply({"pause": ["Steam.exe"]}, self.ps, self.state)
        self.ps.procs[10] = FakeProc(10, "OtroPrograma.exe", ctime=999.0)   # el PID lo reutilizó otro programa
        focus.restore(self.ps, self.state)
        self.assertFalse(self.ps.procs[10].suspended)

    def test_restore_if_stale_only_when_no_job_or_deadline_passed(self):
        focus.apply({"pause": ["Steam.exe"]}, self.ps, self.state, max_minutes=60)
        self.assertEqual(focus.restore_if_stale(True, self.ps, self.state), 0)       # tarea en curso: se respeta
        self.assertTrue(self.ps.procs[10].suspended)
        data = json.loads(self.state.read_text())
        data["deadline"] = time.time() - 1                                            # plazo vencido
        self.state.write_text(json.dumps(data))
        self.assertGreater(focus.restore_if_stale(True, self.ps, self.state), 0)
        self.assertFalse(self.ps.procs[10].suspended)

    def test_crash_recovery_without_active_job(self):
        focus.apply({"pause": ["Steam.exe"]}, self.ps, self.state)
        self.assertGreater(focus.restore_if_stale(False, self.ps, self.state), 0)
        self.assertFalse(self.ps.procs[10].suspended)

    def test_empty_profile_changes_only_ollama_priority_and_missing_psutil_is_reported(self):
        focus.apply({}, self.ps, self.state)
        self.assertEqual([p.nice() for p in self.ps.procs.values() if p.pid != 14], [8] * 7)
        import ai.focus as f
        orig = f._ps
        f._ps = lambda ps: (_ for _ in ()).throw(ImportError())
        try:
            self.assertEqual(f.apply({"lower": ["x"]}, None, self.state)["skipped"][0][1], "psutil no está instalado")
        finally:
            f._ps = orig


if __name__ == "__main__":
    unittest.main()
