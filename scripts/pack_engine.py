"""Packs the helper (src/ptpilot) into app/engine/ so the app runs without Python installed.

    uv run --with pyinstaller python scripts/pack_engine.py
"""
import os
import shutil
from pathlib import Path

import PyInstaller.__main__

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "app" / "build" / "engine-work"
WORK.mkdir(parents=True, exist_ok=True)
entry = WORK / "ptpilot_engine.py"
entry.write_text("from ptpilot.service import main\nmain()\n", encoding="utf-8")
shutil.rmtree(ROOT / "app" / "engine", ignore_errors=True)
PyInstaller.__main__.run([
    str(entry), "--name", "ptpilot-engine", "--noconfirm", "--clean", "--onedir", "--console", "--log-level", "WARN",
    "--paths", str(ROOT / "src"), "--distpath", str(WORK / "dist"), "--workpath", str(WORK / "work"), "--specpath", str(WORK),
    "--add-data", f"{ROOT / 'src' / 'ptpilot' / 'ear.json'}{os.pathsep}ptpilot", "--collect-submodules", "ptpilot",
    *[x for m in ("tkinter", "matplotlib", "PIL", "IPython", "pytest", "setuptools", "PyInstaller", "mcp", "uvicorn", "starlette") for x in ("--exclude-module", m)],
])
shutil.move(str(WORK / "dist" / "ptpilot-engine"), str(ROOT / "app" / "engine"))
print(sum(f.stat().st_size for f in (ROOT / "app" / "engine").rglob("*") if f.is_file()) // 1_000_000, "MB")
