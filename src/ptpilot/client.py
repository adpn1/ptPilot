"""The Pro Tools client ptPilot uses, with ptPilot's own guard.

ptPilot may change only sessions it made itself. Anything else needs a one-time permit for one command on
one path, and only three exist: save the original before copying it, close the open session, and open
a session the user asked for. With PILOT_SANDBOX set (tests), everything must also be inside that folder.
"""
from __future__ import annotations

import contextvars
import os
from collections import deque
from pathlib import Path

from protools_mcp import audit
from protools_mcp.ptsl_client import ProToolsClient, _norm, is_under
from protools_mcp.settings import Settings

_READS = {"ExportSessionInfoAsText"}  # reads, though not named Get* (only ever used with ESI_String)


class NotAllowed(PermissionError):
    code = "NOT_ALLOWED"


class PilotClient(ProToolsClient):
    def __init__(self, engine_factory=None, sandbox: str | None = None):
        sandbox = sandbox or os.environ.get("PILOT_SANDBOX")
        super().__init__(Settings(sessions_root="", sandbox_root=sandbox or "", company_name="ptPilot", application_name="ptPilot"),
                         mode="test", engine_factory=engine_factory)  # never "live": the guard below decides
        self.sandbox = sandbox
        self._own: set[Path] = set()
        self._permits: set[tuple[str, Path]] = set()
        self._command = ""
        self.recent: deque = deque(maxlen=200)

    def log_here(self) -> None:
        """Keep this thread's last 200 calls in memory instead of writing every poll to disk."""
        audit._current.set({"ptsl": self.recent})

    def own(self, path: str | Path) -> None:
        """Declare a session file ptPilot is about to make. It must not exist yet."""
        if Path(path).exists():
            raise NotAllowed(f"'{path}' already exists, so ptPilot will not write to it.")
        self._own.add(_norm(path))

    def owns(self, path: str | Path | None) -> bool:
        return path is not None and _norm(path) in self._own

    def permit(self, command: str, path: str | Path) -> None:
        self._permits.add((command, _norm(path)))

    def _call(self, command, fn, *, target=None):
        with self._lock:
            self._command = command
            return super()._call(command, fn, target=target)

    def in_sandbox(self, path) -> bool:
        return True if not self.sandbox else is_under(path, self.sandbox)

    def assert_mutable(self, target=None) -> None:
        command = self._command
        if command in _READS:
            return
        open_path = self.session_path()
        self._command = command  # session_path() went through _call too
        for p in (open_path, target):
            if p and not self.in_sandbox(p):
                raise NotAllowed(f"Test run: '{p}' is outside the sandbox.")
        if command in ("OpenSession", "CreateSession"):
            if open_path:
                raise NotAllowed(f"'{open_path}' is still open.")
            if target and (self.owns(target) or self._use(command, target)):
                return
            raise NotAllowed(f"ptPilot was not asked to open '{target}'.")
        if target and not self.owns(target):
            raise NotAllowed(f"'{target}' is not a session ptPilot made.")
        if open_path and (self.owns(open_path) or command == "SaveSessionAs" or self._use(command, open_path)):
            return
        raise NotAllowed(f"{command}: '{open_path}' is not a session ptPilot made.")

    def _use(self, command: str, path) -> bool:
        key = (command, _norm(path))
        if key in self._permits:
            self._permits.discard(key)
            return True
        return False

    # ---- calls ptPilot needs on top of the engine's

    def raw_tracks(self) -> list[dict]:
        body = self._session_read("GetTrackList") or {}
        tracks = list(body.get("track_list") or [])
        total = (body.get("pagination_response") or {}).get("total")
        while isinstance(total, int) and len(tracks) < total:
            page = self._raw("GetTrackList", {"track_filter_list": [{"filter": "All", "is_inverted": False}],
                                              "is_filter_list_additive": True,
                                              "pagination_request": {"limit": 500, "offset": len(tracks)}}) or {}
            if not page.get("track_list"):
                break
            tracks += page["track_list"]
        return tracks

    def copy_session(self, ptx: Path) -> None:
        """Save As into an existing folder. The copy becomes the open session."""
        self.own(ptx)
        self._raw("SaveSessionAs", {"session_name": ptx.stem, "session_location": str(ptx.parent)}, target=str(ptx))
        if _norm(self.session_path() or "x") != _norm(ptx):
            raise RuntimeError("Pro Tools did not open the copy.")

    def info_text(self, **options) -> str:
        body = {"include_file_list": False, "include_clip_list": False, "include_markers": True, "include_plugin_list": True,
                "include_track_edls": True, "show_sub_frames": False, "include_user_timestamps": False,
                "track_list_type": "AllTracks", "fade_handling_type": "ShowCrossfades", "track_offset_options": "Samples",
                "text_as_file_format": "UTF8", "output_type": "ESI_String", "output_path": "",
                "location_type": "TLType_Samples", **options}
        return (self._raw("ExportSessionInfoAsText", body) or {}).get("session_info", "")
