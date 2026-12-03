#!/usr/bin/env python3
"""Lanza la interfaz de MEMORIA (Streamlit) desde esta misma carpeta."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
APP = BASE_DIR / "app.py"


def main() -> int:
    if not APP.is_file():
        print(f"No se encontró {APP}.")
        return 1
    print(f"Iniciando MEMORIA desde: {BASE_DIR}")
    return subprocess.run(
        [sys.executable, "-m", "streamlit", "run", str(APP)],
        cwd=str(BASE_DIR),
        check=False,
    ).returncode


if __name__ == "__main__":
    sys.exit(main())
