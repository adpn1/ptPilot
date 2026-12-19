"""Layer 3: the only module that imports ptsl / grpc.

ProToolsClient wraps py-ptsl behind plain Python values (ints, human strings, dicts) so the
layers above never see PTSL enum names. Every PTSL call goes through `_raw` (JSON in, JSON out)
or `_call` (a py-ptsl Engine method), which:
  - connects lazily and reconnects once on a gRPC failure,
  - writes the call to the audit log,
  - refuses mutating commands in test mode unless the session is in the sandbox.

A command counts as read-only only if its name starts with "Get" (or is HostReadyCheck).
Everything else is treated as mutating and goes through `assert_mutable` first (fail-safe).
"""
from __future__ import annotations

import contextlib
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

import grpc
from ptsl import PTSL_pb2 as pt
from ptsl.engine import Engine
from ptsl.errors import CommandError

from . import audit
from .settings import Settings, current_mode, load_settings


# ---------------------------------------------------------------- errors

class SandboxViolation(PermissionError):
    """A mutating call was refused because test mode is on and the target is outside the sandbox."""

    code = "SANDBOX_VIOLATION"


class PTSLUnavailable(ConnectionError):
    """Pro Tools (PTSL gRPC) could not be reached."""

    code = "PTSL_UNAVAILABLE"


class PTSLError(RuntimeError):
    """PTSL answered with a Failed status."""

    code = "PTSL_ERROR"

    def __init__(self, command: str, error_type: int | None, error_name: str | None, message: str):
        self.command = command
        self.error_type = error_type
        self.error_name = error_name
        self.message = message
        super().__init__(f"{command} failed: {error_name or error_type}: {message}")


# ---------------------------------------------------------------- enum maps (verified 2026-12-07, PT 2026.R1.1)

SAMPLE_RATES = {
    "SR_44100": 44100, "SR_48000": 48000, "SR_88200": 88200,
    "SR_96000": 96000, "SR_176400": 176400, "SR_192000": 192000,
}

# GetSessionBitDepth.current_setting arrives as "Bit24" in JSON; py-ptsl Engine returns the int (3).
BIT_DEPTHS = {
    "Bit16": "16-bit", "BDepth_16": "16-bit", 2: "16-bit",
    "Bit24": "24-bit", "BDepth_24": "24-bit", 3: "24-bit",
    "Bit32Float": "32-bit float", "BDepth_32Float": "32-bit float", 4: "32-bit float",
}

COUNTER_FORMATS = {
    "BarsBeats": "Bars|Beats", "MinSecs": "Min:Sec", "TimeCode": "Timecode",
    "FeetFrames": "Feet+Frames", "Samples": "Samples",
}

# Request-side enum names for CreateSession (human value -> PTSL JSON name).
FILE_TYPES = {"wav": "FT_WAVE", "aiff": "FT_AIFF"}
BIT_DEPTH_ARGS = {"16": "Bit16", "24": "Bit24", "32_float": "Bit32Float"}

TRACK_TYPES = {
    "TT_Audio": "audio", "TT_Aux": "aux", "TT_Instrument": "instrument", "TT_Midi": "midi",
    "TT_Master": "master", "TT_Vca": "vca", "TT_Video": "video",
    "TT_BasicFolder": "basic_folder", "TT_RoutingFolder": "routing_folder",
    "TT_Tempo": "tempo", "TT_Markers": "markers", "TT_Meter": "meter",
    "TT_KeySignature": "key_signature", "TT_ChordSymbols": "chord_symbols",
    "TT_Heat": "heat", "TT_CompLane": "comp_lane", "TT_Unknown": "unknown",
}

TRACK_FORMATS = {"TF_Mono": "mono", "TF_Stereo": "stereo", "TF_None": "none", "TF_Unknown": "unknown"}

TIMEBASES = {"TTB_Samples": "samples", "TTB_Ticks": "ticks", "TTB_None": "none", "TTB_Unknown": "unknown"}

NO_SESSION_ERROR_TYPES = {pt.CommandErrorType.Value("PT_NoOpenedSession")}


def human_bit_depth(value: Any) -> str | None:
    return BIT_DEPTHS.get(value)


def human_counter_format(value: str | None) -> str | None:
    if value is None:
        return None
    return COUNTER_FORMATS.get(value, value)


def human_sample_rate(value: Any) -> int | None:
    if isinstance(value, int):
        return value
    return SAMPLE_RATES.get(value)


def human_track_type(value: str | None) -> str:
    if not value:
        return "unknown"
    return TRACK_TYPES.get(value, value.removeprefix("TT_").lower())


def human_track_format(value: str | None) -> str:
    if not value:
        return "unknown"
    if value in TRACK_FORMATS:
        return TRACK_FORMATS[value]
    # TF_5_1 -> "5.1", TF_7_1_4 -> "7.1.4", TF_1stOrderAmbisonics -> "1storderambisonics"
    return value.removeprefix("TF_").replace("_", ".").lower()


def human_timebase(value: str | None) -> str:
    if not value:
        return "unknown"
    return TIMEBASES.get(value, value.removeprefix("TTB_").lower())


def normalize_track(raw: dict) -> dict:
    """One GetTrackList track_list entry -> plain dict with human values."""
    attrs = raw.get("track_attributes") or {}
    return {
        "name": raw.get("name", ""),
        "index": raw.get("index"),
        "id": raw.get("id"),
        "type": human_track_type(raw.get("type")),
        "format": human_track_format(raw.get("format")),
        "timebase": human_timebase(raw.get("timebase")),
        "color": raw.get("color"),
        "parent_folder": raw.get("parent_folder_name") or None,
        "hidden": _flag(attrs.get("is_hidden")),
        "inactive": _flag(attrs.get("is_inactive")),
        "muted": _flag(attrs.get("is_muted")),
        "soloed": _flag(attrs.get("is_soloed")),
        "record_armed": _flag(attrs.get("is_record_enabled")),
        "selected": _flag(attrs.get("is_selected")),
    }


# TrackAttributeState (is_hidden, is_inactive, ...): "None" or one of these. Others are plain bools.
_SET_STATES = {
    "SetExplicitly", "SetImplicitly", "SetExplicitlyAndImplicitly",
    "TAState_SetExplicitly", "TAState_SetImplicitly", "TAState_SetExplicitlyAndImplicitly",
}


def _flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return value in _SET_STATES


# ---------------------------------------------------------------- path guard

def _norm(path: str | os.PathLike) -> Path:
    return Path(os.path.normcase(str(Path(path).resolve(strict=False))))


def is_under(path: str | os.PathLike, root: str | os.PathLike) -> bool:
    """True when `path` is `root` or inside it. Resolves `..`, ignores case and trailing slashes."""
    p, r = _norm(path), _norm(root)
    return p == r or r in p.parents


def session_file(location: str, name: str) -> str:
    """Where Pro Tools puts a new session made with this name in this location."""
    return str(Path(location) / name / f"{name}.ptx")


def command_id(command: str) -> int:
    """PTSL CommandId for a bare name. Newer commands (SetTrackColor, DeleteTracks, ...) exist
    only as `CId_<Name>` in PTSL_pb2; older ones have both spellings."""
    if command in pt.CommandId.keys():
        return pt.CommandId.Value(command)
    return pt.CommandId.Value(f"CId_{command}")


def is_read_only(command: str) -> bool:
    return command.startswith("Get") or command == "HostReadyCheck"


# ---------------------------------------------------------------- client

EngineFactory = Callable[..., Any]


def _default_engine_factory(*, company_name: str, application_name: str, address: str) -> Engine:
    return Engine(company_name=company_name, application_name=application_name, address=address)


class ProToolsClient:
    def __init__(self, settings: Settings | None = None, mode: str | None = None,
                 engine_factory: EngineFactory | None = None):
        self.settings = settings or load_settings()
        self.mode = mode or current_mode()
        self._factory = engine_factory or _default_engine_factory
        self._engine: Any = None
        self._lock = threading.RLock()
        self.ptsl_version: int | None = None

    # ---- lifecycle

    def connect(self) -> None:
        with self._lock:
            if self._engine is not None:
                return
            t0 = time.perf_counter()
            try:
                # py-ptsl prints "Pro Tools Not Ready" to stdout during connect; stdout is the MCP pipe.
                with contextlib.redirect_stdout(sys.stderr):
                    self._engine = self._factory(company_name=self.settings.company_name,
                                                 application_name=self.settings.application_name,
                                                 address=self.settings.ptsl_address)
            except grpc.RpcError as exc:
                audit.note_ptsl("RegisterConnection", (time.perf_counter() - t0) * 1000, False, _grpc_text(exc))
                raise PTSLUnavailable(
                    f"Pro Tools is not reachable at {self.settings.ptsl_address}. "
                    "Is Pro Tools running with a session-capable window open?") from exc
            audit.note_ptsl("RegisterConnection", (time.perf_counter() - t0) * 1000, True)
            # Version check without the retry path, so a failing connect cannot recurse.
            t0 = time.perf_counter()
            try:
                body = self._engine.client.run_command(pt.CommandId.Value("GetPTSLVersion"), {}) or {}
            except (grpc.RpcError, CommandError) as exc:
                audit.note_ptsl("GetPTSLVersion", (time.perf_counter() - t0) * 1000, False, str(exc))
                self.close()
                raise PTSLUnavailable(f"Connected, but GetPTSLVersion failed: {exc}") from exc
            audit.note_ptsl("GetPTSLVersion", (time.perf_counter() - t0) * 1000, True)
            self.ptsl_version = body.get("version")

    def close(self) -> None:
        with self._lock:
            if self._engine is not None:
                try:
                    self._engine.close()
                finally:
                    self._engine = None

    def _reconnect(self) -> None:
        self.close()
        self.connect()

    # ---- transport

    def _raw(self, command: str, body: dict | None = None, *, target: str | None = None) -> dict | None:
        """Run one PTSL command by name with a JSON body. Returns the JSON response (or None)."""
        cid = command_id(command)
        return self._call(command, lambda eng: eng.client.run_command(cid, body or {}), target=target)

    def _call(self, command: str, fn: Callable[[Any], Any], *, target: str | None = None) -> Any:
        """Run `fn(engine)` as PTSL command `command`, with guard, audit and one reconnect."""
        if not is_read_only(command):
            self.assert_mutable(target)
        with self._lock:
            if self._engine is None:
                self.connect()
            for attempt in (1, 2):
                t0 = time.perf_counter()
                try:
                    result = fn(self._engine)
                except CommandError as exc:
                    err = PTSLError(command, exc.error_type, exc.error_name, exc.message)
                    audit.note_ptsl(command, (time.perf_counter() - t0) * 1000, False, str(err))
                    raise err from exc
                except grpc.RpcError as exc:
                    audit.note_ptsl(command, (time.perf_counter() - t0) * 1000, False, _grpc_text(exc))
                    # Reads retry once. Mutations retry only if the request surely never arrived.
                    retry_ok = is_read_only(command) or _grpc_code(exc) == grpc.StatusCode.UNAVAILABLE
                    if attempt == 1 and retry_ok:
                        self._reconnect()
                        continue
                    self.close()
                    raise PTSLUnavailable(f"{command}: gRPC error {_grpc_text(exc)}") from exc
                audit.note_ptsl(command, (time.perf_counter() - t0) * 1000, True)
                return result
        raise AssertionError("unreachable")

    # ---- guard

    def assert_mutable(self, target: str | os.PathLike | None = None) -> None:
        """Raise SandboxViolation in test mode unless every affected path is inside sandbox_root.

        Affected paths: the open session (if any) and `target` (if given, e.g. a new session path).
        With neither, there is nothing provably inside the sandbox, so the call is refused.
        """
        if self.mode == "live":
            return
        root = self.settings.sandbox_root
        paths: list[str] = []
        open_path = self.session_path()
        if open_path:
            paths.append(open_path)
        if target:
            paths.append(str(target))
        if not paths:
            raise SandboxViolation("Test mode: no session is open and no target path was given.")
        for p in paths:
            if not is_under(p, root):
                raise SandboxViolation(
                    f"Test mode: '{p}' is outside the sandbox '{root}'. "
                    "Only sandbox sessions can be changed. Set PTMCP_MODE=live for real use.")

    def in_sandbox(self, path: str | os.PathLike) -> bool:
        return is_under(path, self.settings.sandbox_root)

    # ---- reads

    def session_path(self) -> str | None:
        """Path of the open session's .ptx, or None when no session is open."""
        body = self._session_read("GetSessionPath")
        if body is None:
            return None
        return ((body.get("session_path") or {}).get("path")) or None

    def session_name(self) -> str | None:
        body = self._session_read("GetSessionName")
        if body is None:
            return None
        return body.get("session_name") or None

    def session_info(self) -> dict | None:
        """{name, path, sample_rate, bit_depth, counter_format} or None when no session is open."""
        name = self.session_name()
        if name is None:
            return None
        rate = (self._raw("GetSessionSampleRate") or {}).get("sample_rate")
        depth = (self._raw("GetSessionBitDepth") or {}).get("current_setting")
        counter = (self._raw("GetMainCounterFormat") or {}).get("current_setting")
        return {
            "name": name,
            "path": self.session_path(),
            "sample_rate": human_sample_rate(rate),
            "bit_depth": human_bit_depth(depth),
            "counter_format": human_counter_format(counter),
        }

    def track_list(self) -> list[dict]:
        """All tracks, normalized. Empty list when no session is open."""
        # py-ptsl Engine.track_list() returns no tracks on PT 2026.R1.1 (it sends a pagination
        # request with is_filter_list_additive=false). An empty body returns every track.
        body = self._session_read("GetTrackList")
        if body is None:
            return []
        raw = list(body.get("track_list") or [])
        total = (body.get("pagination_response") or {}).get("total")
        while isinstance(total, int) and len(raw) < total:
            page = self._raw("GetTrackList", {
                "track_filter_list": [{"filter": "All", "is_inverted": False}],
                "is_filter_list_additive": True,
                "pagination_request": {"limit": 500, "offset": len(raw)},
            }) or {}
            more = page.get("track_list") or []
            if not more:
                break
            raw.extend(more)
        return [normalize_track(t) for t in raw]

    def color_palette(self) -> list[str]:
        """Track colour palette as "#RRGGBB" strings. SetTrackColor's color_index is position + 1."""
        body = self._raw("GetColorPalette", {"color_palette_target": "CPTarget_Tracks"}) or {}
        # Entries arrive as "#AARRGGBB" (verified: index 1 "#ff2c00fc" is the violet-blue swatch).
        return ["#" + c.lstrip("#")[-6:].upper() for c in body.get("color_list") or []]

    # ---- timeline reads (P4B)

    def time_as(self, location: str, from_type: str, to_type: str) -> str:
        """GetTimeAsType: convert `location` (in TLType `from_type`) with the session's tempo map."""
        body = self._raw("GetTimeAsType", {"location": {"location": location, "time_type": from_type},
                                           "time_type": to_type}) or {}
        return ((body.get("converted_location") or {}).get("location") or "").strip()

    def memory_locations(self) -> list[dict]:
        """Raw GetMemoryLocations entries (start_time in each one's reference format)."""
        return list((self._raw("GetMemoryLocations") or {}).get("memory_locations") or [])

    def timeline_selection(self, location_type: str = "TLType_Samples") -> dict:
        return self._raw("GetTimelineSelection", {"location_type": location_type}) or {}

    def clip_list(self) -> list[dict]:
        """Clip list entries. The JSON key is `clip_list` (the proto field is `clips`)."""
        body = self._raw("GetClipList") or {}
        return list(body.get("clip_list") or body.get("clips") or [])

    def import_audio(self, files: list[str], operation: str, destination: str) -> dict:
        """ImportAudioToClipList (mutating, guarded). `operation`: CopyAudio | ConvertAudio."""
        return self._raw("ImportAudioToClipList", {"file_list": files, "audio_operations": operation,
                                                   "destination_path": destination}) or {}

    def run(self, command: str, body: dict | None = None) -> dict | None:
        """Run one planned PTSL action (track layout/update). Guarded like every non-Get call."""
        return self._raw(command, body)

    # ---- session lifecycle (mutating; the guard checks the open session and `target`)

    def create_session(self, name: str, location: str, *, sample_rate: int, bit_depth: str,
                       file_format: str, interleaved: bool,
                       template_group: str | None = None, template_name: str | None = None) -> None:
        """Create <location>\\<name>\\<name>.ptx. Close any open session first (avoids a dialog)."""
        body: dict[str, Any] = {
            "session_name": name,
            "session_location": location,
            "file_type": FILE_TYPES[file_format],
            "sample_rate": f"SR_{sample_rate}",
            "bit_depth": BIT_DEPTH_ARGS[bit_depth],
            "input_output_settings": "IO_Last",
            "is_interleaved": interleaved,
            "is_cloud_project": False,
            "create_from_template": template_name is not None,
        }
        if template_name is not None:
            body["template_group"] = template_group
            body["template_name"] = template_name
        self._raw("CreateSession", body, target=session_file(location, name))

    def open_session(self, path: str) -> None:
        self._raw("OpenSession", {"session_path": path}, target=path)

    def close_session(self, save: bool) -> None:
        self._raw("CloseSession", {"save_on_close": save})

    def save_session(self) -> None:
        self._raw("SaveSession")

    def save_session_as(self, name: str, location: str) -> None:
        """Save as <location>\\<name>\\<name>.ptx. The folder must be made by the caller."""
        # Unlike CreateSession, SaveSessionAs puts the .ptx directly in session_location.
        ptx = session_file(location, name)
        self._raw("SaveSessionAs", {"session_name": name, "session_location": str(Path(ptx).parent)},
                  target=ptx)

    def _session_read(self, command: str) -> dict | None:
        """Run a session read; None when PTSL says no session is open."""
        try:
            return self._raw(command) or {}
        except PTSLError as exc:
            if _is_no_session(exc):
                return None
            raise


def _is_no_session(exc: PTSLError) -> bool:
    if exc.error_type in NO_SESSION_ERROR_TYPES:
        return True
    msg = (exc.message or "").lower()
    return "no session" in msg or "no open session" in msg or "session is not open" in msg


def _grpc_code(exc: grpc.RpcError) -> Any:
    code = getattr(exc, "code", None)
    return code() if callable(code) else None


def _grpc_text(exc: grpc.RpcError) -> str:
    code = _grpc_code(exc)
    details = getattr(exc, "details", None)
    det = details() if callable(details) else str(exc)
    return f"{getattr(code, 'name', code)}: {det}"
