"""The helper process behind the app. One JSON message per line on stdin/stdout; nothing listens on the network.

  in   {"id": 1, "do": "preview", "with": {...}}
  out  {"id": 1, "ok": true, "result": ...} | {"id": 1, "ok": false, "error": {"code", "text"}}
       {"event": "progress" | "dialog", ...}   (while a job runs)
"""
from __future__ import annotations

import json
import os
import queue
import socket
import sys
import threading
import traceback
from pathlib import Path

from protools_mcp.ptsl_client import PTSLError, PTSLUnavailable

from . import audio, dialogs, rules, sorter, stems
from .client import NotAllowed, PilotClient, _norm
from .plan import build_plan, check_plan
from .settings import Store, defaults
from .snippets import Snippets
from .sorter import PilotError

PORT = 31416
EXPECTED = {"NO_SESSION", "NO_FILES", "SESSION_OPEN", "EXISTS", "BAD_NAME", "BAD_PLACE", "BLOCKED", "SESSION_CHANGED", "NO_PRO_TOOLS"}


class Service:
    DO = ("status", "get_settings", "save_settings", "reset_settings", "learnable", "remember", "read", "preview", "scan", "preview_stems",
          "snippet", "sort", "build", "switch", "close_song")

    def __init__(self, send, store: Store | None = None, client: PilotClient | None = None):
        self.send = send
        self.store = store or Store()
        self.client = client or PilotClient()
        self.client.log_here()
        self.snips = Snippets(self.client)
        self.session: dict | None = None  # last read; previews are planned from it
        self.stems: dict | None = None
        self.reads = 0

    # ---- what the app can ask for

    def status(self) -> dict:
        """Cheap enough to ask every two seconds."""
        if not _listening():
            self.client.close()
            return {"state": "closed"}
        asking = next((t for _, t in dialogs.open_dialogs()), None)
        if asking:
            return {"state": "dialog", "dialog": asking}
        try:
            path = self.client.session_path()
        except PTSLUnavailable:
            return {"state": "starting"}
        if not path:
            return {"state": "empty"}
        out = {"state": "open", "path": path, "name": Path(path).stem, "tracks": len(self.client.raw_tracks())}
        for h in self.store.history():
            if _norm(h["copy"]) == _norm(path) and Path(h["original"]).exists():
                return {**out, "undo": h}
            if _norm(h["original"]) == _norm(path) and Path(h["copy"]).exists():
                return {**out, "redo": h}
        return out

    def get_settings(self) -> dict:
        notice, self.store.notice = self.store.notice, None
        return {"settings": self.store.data, "defaults": defaults(), "builtin": rules.builtin_words(), "notice": notice}

    def save_settings(self, settings: dict) -> dict:
        return self.store.save(settings)

    def reset_settings(self) -> dict:
        return self.store.reset()

    def learnable(self, name: str) -> str | None:
        return rules.learnable(name)

    def remember(self, name: str, group: str, slot: str | None = None) -> dict:
        text = rules.learnable(name)
        return self.store.remember(text, group, slot) if text else self.store.data

    def read(self) -> dict:
        """Read the open song and plan it."""
        self.session = sorter.read_session(self.client)
        self.reads += 1
        return self.preview()

    def preview(self, overrides: dict | None = None, layout: dict | None = None) -> dict:
        if not self.session:
            raise PilotError("No song has been read yet.", "NO_SESSION")
        s = self.session
        blocked = sorter.blockers(s["tracks"])
        out = {"kind": "session", "name": s["name"], "path": s["path"], "before": s["tracks"], "blocked": blocked,
               "warnings": sorter.warnings(s["takes"])}
        if not blocked:
            out["plan"] = self._plan(s["tracks"], overrides, layout)
            out["copy"] = sorter.copy_path(Path(s["path"])).stem
        return out

    def scan(self, paths: list[str]) -> dict:
        found = stems.scan(paths, self.store.data["tidy_names"])
        if not found["files"]:
            raise PilotError("No WAV or AIFF files in there.", "NO_FILES")
        self.stems = found
        return self.preview_stems()

    def preview_stems(self, overrides: dict | None = None, layout: dict | None = None) -> dict:
        s = self.stems
        if not s:
            raise PilotError("No files have been read yet.", "NO_FILES")
        tracks = stems.as_tracks(s["files"])
        return {"kind": "stems", "name": s["title"], "folder": s["folder"], "before": tracks, "plan": self._plan(tracks, overrides, layout),
                "warnings": s["skipped"], "blocked": None}

    def snippet(self, track: str, kind: str = "session") -> dict | None:
        if kind == "stems":
            f = next((f for f in (self.stems or {}).get("files", []) if f["name"] == track), None)
            return audio.preview([(Path(f["path"]), 0, None)]) if f else None
        return self.snips.get(track, self.reads)

    def sort(self, path: str, overrides: dict | None = None, layout: dict | None = None) -> dict:
        with dialogs.Watcher(self._dialog):
            return sorter.sort_session(self.client, path, self.store.data, overrides or {}, self._progress,
                                       lambda original, copy: self.store.add_history(original, copy, sorter.now()), layout)

    def build(self, name: str, location: str, overrides: dict | None = None, layout: dict | None = None) -> dict:
        with dialogs.Watcher(self._dialog):
            out = stems.build_session(self.client, (self.stems or {}).get("files") or [], name, location, self.store.data,
                                      overrides or {}, self._progress, layout)
        return {**out, "bpm": (self.stems or {}).get("bpm")}

    def switch(self, to: str) -> dict:
        """Undo and redo: only between a song and the copy ptPilot made of it."""
        if not any(to in (h["original"], h["copy"]) for h in self.store.history()):
            raise PilotError("ptPilot did not make that song.", "NOT_ALLOWED")
        with dialogs.Watcher(self._dialog):
            sorter.switch_session(self.client, to)
        return self.status()

    def close_song(self, path: str) -> dict:
        """Save and close the open song, so a new one can be built. The app asks the user first."""
        current = self.client.session_path()
        if current and _norm(current) == _norm(path):
            if not self.client.owns(current):
                self.client.permit("CloseSession", current)
            with dialogs.Watcher(self._dialog):
                self.client.close_session(save=True)
        return self.status()

    # ---- plumbing

    def _plan(self, tracks: list[dict], overrides: dict | None, layout: dict | None = None) -> dict:
        p = build_plan(tracks, self.store.data, overrides, layout)
        check_plan(tracks, p)
        return p.dict()

    def _progress(self, what: str, part: float) -> None:
        self.send({"event": "progress", "what": what, "part": round(part, 3)})

    def _dialog(self, title: str | None) -> None:
        self.send({"event": "dialog", "title": title})

    def handle(self, msg: dict) -> dict:
        try:
            if msg.get("do") not in self.DO:
                raise PilotError("Unknown request.")
            return {"id": msg.get("id"), "ok": True, "result": getattr(self, msg["do"])(**(msg.get("with") or {}))}
        except Exception as exc:  # noqa: BLE001 - every failure becomes an answer
            return {"id": msg.get("id"), "ok": False, "error": self._explain(exc)}

    def _explain(self, exc: Exception) -> dict:
        if isinstance(exc, (PilotError, NotAllowed)):
            out = {"code": exc.code, "text": str(exc)}
        elif isinstance(exc, PTSLUnavailable):
            out = {"code": "NO_PRO_TOOLS", "text": "Pro Tools is not answering. Is it still open?"}
        elif isinstance(exc, PTSLError):
            out = {"code": "PRO_TOOLS", "text": f"Pro Tools said no: {exc.message or exc.error_name}"}
        else:
            out = {"code": "BUG", "text": "Something went wrong inside ptPilot."}
        if out["code"] not in EXPECTED:
            self._log(exc)
        return out

    def _log(self, exc: Exception) -> None:
        try:
            self.store.folder.mkdir(parents=True, exist_ok=True)
            path = self.store.folder / "ptpilot.log"
            old = path.read_text(encoding="utf-8")[-200_000:] if path.exists() else ""
            calls = "\n".join(json.dumps(c, default=str, ensure_ascii=False) for c in list(self.client.recent)[-30:])
            path.write_text(f"{old}\n== {sorter.now()}\n{''.join(traceback.format_exception(exc))}{calls}\n", encoding="utf-8")
        except OSError:
            pass


def _listening() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=0.4):
            return True
    except OSError:
        return False


def main() -> None:
    out = sys.stdout.buffer
    sys.stdout = sys.stderr  # a stray print must not break the line protocol
    lock = threading.Lock()

    def send(msg: dict) -> None:
        with lock:
            out.write(json.dumps(msg, ensure_ascii=True, default=str).encode() + b"\n")
            out.flush()

    jobs: queue.Queue = queue.Queue()

    def work() -> None:
        if "--demo" in sys.argv:
            from .demo import DemoService
            service: Service = DemoService(send)
        else:
            service = Service(send)
        send({"event": "ready"})
        while True:
            send(service.handle(jobs.get()))

    threading.Thread(target=work, daemon=True).start()
    for line in sys.stdin.buffer:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if isinstance(msg, dict):
            jobs.put(msg)
    os._exit(0)  # the app is gone


if __name__ == "__main__":
    main()
