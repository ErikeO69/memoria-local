"""Humo de la interfaz: ejecuta cada pantalla con un Streamlit simulado para cazar errores de código
(nombres mal escritos, columnas que faltan…). No sustituye abrir la app de verdad."""
import importlib
import json
import sys
import unittest
from unittest.mock import MagicMock

from tests.test_ai import Base
from tests.test_episodes import EP, episode_responder


def make_stub(press=(), select_tables=()):
    st = MagicMock()
    st.session_state = {}

    class Col:                      # una columna/pestaña se comporta como st (c[0].button(...) == st.button(...))
        def __getattr__(self, name):
            return getattr(st, name)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    st.columns.side_effect = lambda spec, **k: [Col() for _ in range(spec if isinstance(spec, int) else len(spec))]
    st.tabs.side_effect = lambda names: [Col() for _ in names]
    st.button.side_effect = lambda label, key=None, **k: key in press
    st.checkbox.side_effect = lambda label, value=False, **k: value
    st.selectbox.side_effect = lambda label, options, **k: (list(options)[0] if len(list(options)) else None)
    st.multiselect.side_effect = lambda label, options, default=None, **k: default or []
    st.slider.side_effect = lambda label, a, b, v=None, *x, **k: v if v is not None else a
    st.number_input.side_effect = lambda label, a, b, v=None, *x, **k: v if v is not None else a
    st.text_input.side_effect = lambda label, value="", **k: value
    st.text_area.side_effect = lambda label, value="", **k: value
    st.radio.side_effect = lambda label, options, **k: options[0]
    st.data_editor.side_effect = lambda df, **k: df.assign(sel=True) if (k.get("key") in select_tables and "sel" in df) else df
    st.file_uploader.return_value = []
    st.cache_resource = lambda f: f
    st.fragment = lambda **k: (lambda f: f)
    return st


class TestUISmoke(Base):
    CORPUS = EP

    def test_every_page_renders(self):
        import config
        old_mod = sys.modules.get("streamlit")
        st = make_stub()
        sys.modules["streamlit"] = st
        old_cfg = (config.AI_DB_PATH, config.DB_PATH, config.EXPORTS_DIR, config.FOCUS_STATE_PATH)
        config.AI_DB_PATH, config.DB_PATH = self.tmp / "ai.db", self.path
        config.EXPORTS_DIR, config.FOCUS_STATE_PATH = self.tmp / "exports", self.tmp / "focus.json"
        try:
            from ai import jobs
            from core import discovery
            self.server.responder = episode_responder()
            self.run_job(jobs.plan_episode_job(self.ro, self.store))                  # propuesta de episodio
            self.run_job(jobs.plan_event_job(self.ro, self.store, "qwen3.5:4b"))      # opiniones por evento
            store = self.store
            store.add_link(self.ids[0], self.ids[1], "contradice", "razón", "cita a", "cita b", 1, 2, "m")
            from core import verifier
            verifier.create_episode(self.conn, "Manual", "Resumen", self.ids[:2])
            verifier.set_status(self.conn, self.ids[0], "declarado")
            mods = {}
            for name in ("ai_center", "proposals", "verification", "historial", "analysis", "vocabulary", "dashboard", "imports", "library"):
                mods[name] = importlib.reload(importlib.import_module(f"interface.{name}"))
            conn = self.conn
            st.session_state["focus_scan"] = [{"nombre": "chrome.exe", "procesos": 2, "ram_mb": 900, "cpu_pct": 1.0, "protegido": False, "navegador": True},
                                              {"nombre": "lsass.exe", "procesos": 1, "ram_mb": 20, "cpu_pct": 0.0, "protegido": True, "navegador": False}]
            res = discovery.discover(conn, "proyectos", seeds=["proyecto"], min_count=1, min_score=0.1)
            st.session_state["vocab"] = ("proyectos", res, "proyecto")
            st.session_state["bandeja"] = None
            from database import db
            db.set_setting(conn, "bandeja", f"[{self.ids[0]}, {self.ids[1]}]")
            mods["historial"].render(conn)
            mods["ai_center"].render(conn)
            mods["verification"].render(conn)
            mods["analysis"].render(conn)
            mods["vocabulary"].render(conn)
            mods["dashboard"].render_home(conn)
            mods["dashboard"].render_settings(conn)
            mods["imports"].render(conn)
            mods["library"].render(conn)
            # pestañas con datos reales: historial de lo declarado y episodios aceptados
            st.session_state.clear()
            mods["historial"]._tab_story(conn, store)
            mods["historial"]._tab_episodes(conn)
            self.assertTrue(st.title.called)
        finally:
            config.AI_DB_PATH, config.DB_PATH, config.EXPORTS_DIR, config.FOCUS_STATE_PATH = old_cfg
            if old_mod is None:
                sys.modules.pop("streamlit", None)
            else:
                sys.modules["streamlit"] = old_mod


class TestUIActions(Base):
    """Pulsa botones clave para ejercitar las acciones (crear tareas, lote con vista previa, aceptar episodio)."""
    CORPUS = EP

    def test_button_actions(self):
        import config
        from ai import jobs
        from core import verifier
        from database import db
        self.server.responder = episode_responder()
        self.run_job(jobs.plan_episode_job(self.ro, self.store))
        pid = self.store.episode_proposals("propuesta")[0]["id"]
        old_mod = sys.modules.get("streamlit")
        st = make_stub(press={"t_qwen", "t_interp", "t_deep", "t_manual", "prep_ev", "prep_rel", "h_bulk_confirmado", "h_pending_ok",
                              "h_to_tray", f"hist_epacc_{pid}", "t_refresh"}, select_tables={"h_table"})
        sys.modules["streamlit"] = st
        old_cfg = (config.AI_DB_PATH, config.DB_PATH)
        config.AI_DB_PATH, config.DB_PATH = self.tmp / "ai.db", self.path
        try:
            db.set_setting(self.conn, "bandeja", json.dumps(self.ids[:2]))
            historial = importlib.reload(importlib.import_module("interface.historial"))
            for name in ("ai_center", "proposals", "verification"):
                importlib.reload(importlib.import_module(f"interface.{name}"))
            historial = importlib.reload(importlib.import_module("interface.historial"))
            ai_center = importlib.import_module("interface.ai_center")
            historial.render(self.conn)
            ai_center._render_tasks(self.conn, self.store)
            kinds = {j["kind"] for j in self.store.jobs(50)}
            self.assertTrue({"eventos", "episodios", "relaciones"} <= kinds, kinds)
            self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0], 1)    # episodio aceptado
            self.assertIn("confirmado", self.statuses())                                             # lote aplicado tras la vista previa
        finally:
            config.AI_DB_PATH, config.DB_PATH = old_cfg
            if old_mod is None:
                sys.modules.pop("streamlit", None)
            else:
                sys.modules["streamlit"] = old_mod


if __name__ == "__main__":
    unittest.main()
