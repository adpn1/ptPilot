"""JSONL audit log: one line per MCP tool call (or script run) under logs/audit-YYYYMMDD.jsonl.

Usage:
    with audit.tool_call("get_session_overview", mode, inputs) as rec:
        ...  # every ProToolsClient._raw call inside lands in rec["ptsl"]

PTSL calls made outside any tool_call are written as their own line (tool = "ptsl").
"""
from __future__ import annotations

import contextvars
import json
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from .settings import LOGS_DIR

_current: contextvars.ContextVar[dict | None] = contextvars.ContextVar("ptmcp_audit", default=None)
_lock = threading.Lock()
_log_dir: Path = LOGS_DIR


def set_log_dir(path: Path) -> None:
    """Redirect the log (tests use a temp dir)."""
    global _log_dir
    _log_dir = Path(path)


def log_path(now: datetime | None = None) -> Path:
    now = now or datetime.now()
    return _log_dir / f"audit-{now:%Y%m%d}.jsonl"


def _write(record: dict) -> None:
    line = json.dumps(record, default=str, ensure_ascii=False)
    with _lock:
        _log_dir.mkdir(parents=True, exist_ok=True)
        with log_path().open("a", encoding="utf-8") as f:
            f.write(line + "\n")


@contextmanager
def tool_call(tool: str, mode: str, inputs: dict[str, Any] | None = None) -> Iterator[dict]:
    rec: dict[str, Any] = {
        "ts": datetime.now().astimezone().isoformat(timespec="milliseconds"),
        "tool": tool,
        "mode": mode,
        "inputs": inputs or {},
        "ptsl": [],
    }
    token = _current.set(rec)
    start = time.perf_counter()
    try:
        yield rec
        rec["ok"] = True
    except BaseException as exc:
        rec["ok"] = False
        rec["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        _current.reset(token)
        rec["total_ms"] = round((time.perf_counter() - start) * 1000, 1)
        _write(rec)


def note_ptsl(command: str, ms: float, ok: bool, error: str | None = None) -> None:
    """Record one PTSL call against the current tool call, or as its own line."""
    entry: dict[str, Any] = {"cmd": command, "ms": round(ms, 1), "ok": ok}
    if error:
        entry["error"] = error
    rec = _current.get()
    if rec is not None:
        rec["ptsl"].append(entry)
    else:
        _write({
            "ts": datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "tool": "ptsl",
            "ptsl": [entry],
        })
