"""Phase 5: session_history, audit of every tool, error envelope, dry runs through the MCP layer."""
from __future__ import annotations

import asyncio
import json

import pytest
from fastmcp import Client

from protools_mcp import orchestrator, server, timeline
from protools_mcp.ptsl_client import is_read_only

from conftest import command_error, load_fixture, session_responses, track

OUTSIDE = r"E:\Real Project\song\song.ptx"


def call(tool: str, args: dict):
    async def go():
        async with Client(server.mcp) as c:
            return await c.call_tool(tool, args, raise_on_error=False)
    return asyncio.run(go())


def tool_names() -> list[str]:
    return sorted(t.name for t in asyncio.run(server.mcp.list_tools()))


def audit_lines(folder) -> list[dict]:
    return [json.loads(x) for f in folder.glob("audit-*.jsonl") for x in f.read_text(encoding="utf-8").splitlines()]


def envelope(result) -> dict:
    assert result.is_error
    return json.loads(result.content[0].text)


def mutations(client) -> list[str]:
    return [n for e in client.engines for n, _ in e.calls if not is_read_only(n)]


@pytest.fixture
def wire(monkeypatch, make_client):
    """Point the server at a fake Pro Tools and return the client."""
    monkeypatch.delenv("PTMCP_MODE", raising=False)

    def _wire(responses=None):
        client = make_client(responses or session_responses(tracks=[track("A", 1)]))
        monkeypatch.setattr(server, "get_client", lambda: client)
        return client
    return _wire


# ---------------------------------------------------------------- surface + audit

def test_tool_surface():
    assert len(tool_names()) == 11 and "session_history" in tool_names()


@pytest.mark.parametrize("name", tool_names())
def test_every_registered_tool_logs_one_line(name, wire, monkeypatch, audit_tmp):
    wire()
    monkeypatch.setattr(server.catalog, "search", lambda **kw: [])
    call(name, {})  # succeeds or fails on missing arguments; both must be logged
    lines = [r for r in audit_lines(audit_tmp) if r["tool"] == name]
    assert len(lines) == 1
    assert {"ts", "mode", "inputs", "ptsl", "ok", "total_ms"} <= set(lines[0])


def test_audit_line_has_ptsl_calls_and_result_summary(wire, audit_tmp):
    wire()
    assert not call("get_session_overview", {}).is_error
    rec = audit_lines(audit_tmp)[-1]
    assert rec["ok"] and rec["result"]["track_count"] == 1 and rec["result"]["tracks"] == "1 item(s)"
    assert "GetTrackList" in [c["cmd"] for c in rec["ptsl"]]
    assert all({"cmd", "ms", "ok"} <= set(c) for c in rec["ptsl"])


def test_confirm_token_never_logged(wire, audit_tmp):
    wire()
    step1 = call("update_tracks", {"names": ["A"], "delete": True})
    token = step1.structured_content["confirm_token"]
    call("update_tracks", {"names": ["B"], "delete": True, "confirm_token": token})
    assert token not in "".join(json.dumps(r) for r in audit_lines(audit_tmp))


# ---------------------------------------------------------------- error envelope

def test_error_envelope_refusal(wire, audit_tmp):
    wire()
    body = envelope(call("build_track_layout", {"groups": [{"name": "A"}]}))
    assert set(body) == {"code", "message", "hint"}
    assert body["code"] == "NAME_COLLISION" and not body["message"].startswith("NAME_COLLISION")
    rec = audit_lines(audit_tmp)[-1]
    assert rec["ok"] is False and "NAME_COLLISION" in rec["error"]


@pytest.mark.parametrize("tool,args,code", [
    ("update_tracks", {"names": ["A"], "delete": True, "confirm_token": "bogus"}, "CONFIRM_TOKEN_REQUIRED"),
    ("update_tracks", {"names": "not a list"}, "INVALID_ARGUMENT"),
    ("session_history", {"action": "undo", "steps": 0}, "INVALID_STEPS"),
])
def test_error_envelope_codes(wire, tool, args, code):
    client = wire()
    assert envelope(call(tool, args))["code"] == code
    assert mutations(client) == []


def test_error_envelope_non_sandbox_and_ptsl(wire):
    client = wire(session_responses(path=OUTSIDE, tracks=[track("A", 1)]))
    assert envelope(call("update_tracks", {"names": ["A"], "mute": True}))["code"] == "NON_SANDBOX_SESSION_OPEN"
    assert mutations(client) == []
    responses = session_responses(tracks=[track("A", 1)])
    responses["SetTrackMuteState"] = command_error("PT_UnknownError", "boom")
    wire(responses)
    body = envelope(call("update_tracks", {"names": ["A"], "mute": True}))
    assert body["code"] == "PTSL_ERROR" and "boom" in body["message"]


# ---------------------------------------------------------------- dry run: zero mutating calls

ROW = {"id": "k", "filename": "k.wav", "abs_path": r"E:\s\k.wav", "tags": [], "duration_sec": 0.5,
       "sample_rate": 48000, "channels": 2, "exists": True}

DRY_RUNS = [
    ("build_track_layout", {"groups": [{"name": "New", "count": 3, "color": "red"}]}),
    ("update_tracks", {"names": ["A"], "mute": True, "inactive": True}),
    ("update_tracks", {"names": ["A"], "delete": True}),
    ("spot_audio_hits", {"placements": [{"sample_id": "k", "track": "A", "position": 96000}],
                         "time_format": "samples"}),
    ("manage_markers", {"action": "create", "markers": [{"name": "M", "position": 0}], "time_format": "samples"}),
    ("set_selection_and_edit", {"tracks": ["A"], "start": 0, "end": 10, "time_format": "samples",
                                "edit": "duplicate"}),
]


@pytest.mark.parametrize("path", [None, OUTSIDE], ids=["sandbox", "non_sandbox"])
@pytest.mark.parametrize("tool,args", DRY_RUNS)
def test_dry_run_makes_no_mutating_calls(wire, monkeypatch, tool, args, path):
    responses = session_responses(tracks=[track("A", 1)], **({"path": path} if path else {}))
    responses["GetColorPalette"] = load_fixture("GetColorPalette")
    responses["GetMemoryLocations"] = {"memory_locations": []}
    client = wire(responses)
    monkeypatch.setattr(timeline.spot_audio_hits, "__defaults__",
                        ("bars_beats", False, lambda _id: dict(ROW)))
    result = call(tool, {**args, "dry_run": True})
    assert not result.is_error, result.content
    assert result.structured_content["dry_run"] is True
    assert result.structured_content.get("confirm_token") is None
    assert mutations(client) == []


def test_dry_run_delete_leaves_a_real_token_usable(make_client):
    store = orchestrator.ConfirmTokens()
    client = make_client(session_responses(tracks=[track("A", 1)]))
    token = orchestrator.update_tracks(client, ["A"], delete=True, tokens=store).confirm_token
    orchestrator.update_tracks(client, ["A"], delete=True, confirm_token=token, dry_run=True, tokens=store)
    assert token in store._tokens and mutations(client) == []


# ---------------------------------------------------------------- history

@pytest.mark.parametrize("action", ["undo", "redo"])
def test_history(wire, action):
    command = action.capitalize()
    responses = session_responses()
    responses[command] = load_fixture(command)
    client = wire(responses)
    result = call("session_history", {"action": action, "steps": 3})
    got = result.structured_content
    assert got["steps_done"] == 1 and got["operations"] == ["Duplicate"] and got["warnings"]
    assert (command, {"levels": 3}) in client.engines[0].calls


def test_history_guarded(wire):
    client = wire(session_responses(path=OUTSIDE))
    assert envelope(call("session_history", {"action": "undo"}))["code"] == "NON_SANDBOX_SESSION_OPEN"
    assert mutations(client) == []
