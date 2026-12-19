"""Shared fakes: no Pro Tools needed. FakeEngine replays JSON responses by command name."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import grpc
import pytest
from ptsl import PTSL_pb2 as pt
from ptsl.errors import CommandError

from protools_mcp import audit
from protools_mcp.ptsl_client import ProToolsClient
from protools_mcp.settings import Settings

# The MCP server's tests are written around Windows sandbox paths (D:\\...). The server runs on Windows
# only; on a Mac (CI) they are skipped. ptPilot's own tests (tests/ptpilot) run everywhere.
if sys.platform != "win32":
    collect_ignore = ["test_guard.py", "test_layout.py", "test_p5.py", "test_ptsl_client.py", "test_timeline.py", "test_update_tracks.py"]

FIXTURES = Path(__file__).parent / "fixtures"
SANDBOX = r"D:\ptPilot\Sessions\_sandbox"


def load_fixture(command: str) -> dict | None:
    path = FIXTURES / f"{command}.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))["response"]


class FakeRpcError(grpc.RpcError):
    def __init__(self, code=grpc.StatusCode.UNAVAILABLE, details="down"):
        self._code, self._details = code, details

    def code(self):
        return self._code

    def details(self):
        return self._details


def command_error(type_name: str = "PT_NoOpenedSession", message: str = "No session") -> CommandError:
    return CommandError([pt.CommandError(command_error_type=pt.CommandErrorType.Value(type_name),
                                         command_error_message=message)])


class FakeClient:
    def __init__(self, engine):
        self.engine = engine

    def run_command(self, cid, body):
        name = pt.CommandId.Name(cid).removeprefix("CId_")
        self.engine.calls.append((name, body))
        handler = self.engine.responses.get(name)
        if callable(handler):
            return handler(body)
        if isinstance(handler, BaseException):
            raise handler
        return handler


class FakeEngine:
    def __init__(self, responses: dict):
        self.responses = responses
        self.calls: list[tuple[str, dict]] = []
        self.closed = False
        self.client = FakeClient(self)

    def close(self):
        self.closed = True


def session_responses(path: str = SANDBOX + r"\demo\demo.ptx", tracks: list | None = None) -> dict:
    return {
        "GetPTSLVersion": {"version": 2026},
        "GetSessionName": {"session_name": "demo"},
        "GetSessionPath": {"session_path": {"info": {"is_online": False}, "path": path}},
        "GetSessionSampleRate": {"sample_rate": "SR_48000"},
        "GetSessionBitDepth": {"current_setting": "Bit24", "possible_settings": ["Bit16", "Bit24", "Bit32Float"]},
        "GetMainCounterFormat": {"current_setting": "BarsBeats", "possible_settings": ["BarsBeats", "MinSecs"]},
        "GetTrackList": {"pagination_response": {"total": len(tracks or []), "offset": 0, "limit": 0},
                         "track_list": tracks or []},
    }


def track(name: str, index: int, type_: str = "TT_Audio", fmt: str = "TF_Stereo", **attrs) -> dict:
    base_attrs = {"is_inactive": "None", "is_hidden": "None", "is_muted": False}
    base_attrs.update(attrs)
    return {"name": name, "type": type_, "format": fmt, "timebase": "TTB_Samples",
            "id": f"{{id-{index}}}", "index": index, "color": "#ff000000",
            "parent_folder_name": "", "parent_folder_id": "", "track_attributes": base_attrs}


@pytest.fixture
def settings() -> Settings:
    return Settings(sessions_root=r"D:\ptPilot\Sessions", sandbox_root=SANDBOX)


@pytest.fixture(autouse=True)
def audit_tmp(tmp_path):
    audit.set_log_dir(tmp_path / "logs")
    yield tmp_path / "logs"


@pytest.fixture
def make_client(settings):
    def _make(responses: dict, mode: str = "test"):
        engines: list[FakeEngine] = []

        def factory(**_kw):
            eng = FakeEngine(responses)
            engines.append(eng)
            return eng

        client = ProToolsClient(settings=settings, mode=mode, engine_factory=factory)
        client.engines = engines
        return client
    return _make
