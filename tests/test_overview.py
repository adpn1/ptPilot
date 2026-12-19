"""Overview shaping (orchestrator) and the MCP tool, with no Pro Tools."""
from __future__ import annotations

import asyncio
import json

import pytest
from fastmcp import Client

from protools_mcp import orchestrator, server

from conftest import command_error, session_responses, track


class MockClient:
    """Stands in for ProToolsClient at the orchestrator seam."""

    def __init__(self, info, tracks, mode="test", version=2026):
        self.mode, self.ptsl_version = mode, version
        self._info, self._tracks = info, tracks
        self.connected = False

    def connect(self):
        self.connected = True

    def session_info(self):
        return self._info

    def track_list(self):
        return self._tracks


INFO = {"name": "demo", "path": r"d:\x\demo.ptx", "sample_rate": 44100,
        "bit_depth": "32-bit float", "counter_format": "Min:Sec"}


def test_overview_shaping():
    tracks = [{"name": "Kick", "index": 1, "type": "audio", "format": "mono", "parent_folder": "Drums",
               "hidden": False, "inactive": True, "muted": False, "id": "{x}", "color": "#f00"}]
    ov = orchestrator.session_overview(MockClient(INFO, tracks))
    d = ov.model_dump()
    assert d["mode"] == "test" and d["ptsl_version"] == 2026 and d["track_count"] == 1
    assert d["session"] == INFO
    assert d["tracks"] == [{"index": 1, "name": "Kick", "type": "audio", "format": "mono",
                            "folder": "Drums", "hidden": False, "inactive": True, "muted": False}]


def test_overview_no_session():
    client = MockClient(None, [{"name": "ghost"}])
    d = orchestrator.session_overview(client).model_dump()
    assert d["session"] is None and d["tracks"] == [] and d["track_count"] == 0
    assert client.connected


def test_overview_live_mode_reported():
    assert orchestrator.session_overview(MockClient(INFO, [], mode="live")).mode == "live"


def test_overview_through_real_client(make_client):
    tracks = [track("Bass", 1, "TT_Audio", "TF_Mono"), track("Verb", 2, "TT_Aux", "TF_Stereo"),
              track("Drums", 3, "TT_RoutingFolder", "TF_Stereo", is_hidden="SetImplicitly")]
    ov = orchestrator.session_overview(make_client(session_responses(tracks=tracks)))
    assert [(t.name, t.type, t.format, t.hidden) for t in ov.tracks] == [
        ("Bass", "audio", "mono", False), ("Verb", "aux", "stereo", False),
        ("Drums", "routing_folder", "stereo", True)]
    assert ov.session.bit_depth == "24-bit" and ov.session.counter_format == "Bars|Beats"


def test_overview_no_session_through_real_client(make_client):
    responses = session_responses()
    for cmd in ("GetSessionName", "GetSessionPath", "GetTrackList"):
        responses[cmd] = command_error()
    ov = orchestrator.session_overview(make_client(responses))
    assert ov.session is None and ov.tracks == [] and ov.ptsl_version == 2026


@pytest.mark.parametrize("module", ["server", "orchestrator", "schemas", "audit", "settings"])
def test_only_ptsl_client_imports_ptsl_or_grpc(module):
    import ast
    import importlib
    src = importlib.import_module(f"protools_mcp.{module}").__file__
    tree = ast.parse(open(src, encoding="utf-8").read())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            imported.add(node.module.split(".")[0])
    assert not imported & {"ptsl", "grpc"}


def test_mcp_tool_end_to_end_in_memory(monkeypatch, make_client, audit_tmp):
    client = make_client(session_responses(tracks=[track("Bass", 1)]))
    monkeypatch.setattr(server, "get_client", lambda: client)
    monkeypatch.delenv("PTMCP_MODE", raising=False)

    async def call():
        async with Client(server.mcp) as c:
            tools = {t.name: t for t in await c.list_tools()}
            assert "get_session_overview" in tools
            assert tools["get_session_overview"].annotations.read_only_hint is True
            return await c.call_tool("get_session_overview", {})

    res = asyncio.run(call())
    data = res.structured_content
    assert data["mode"] == "test" and data["session"]["sample_rate"] == 48000
    assert [t["name"] for t in data["tracks"]] == ["Bass"]
    rec = json.loads(next(audit_tmp.glob("audit-*.jsonl")).read_text().splitlines()[-1])
    assert rec["tool"] == "get_session_overview" and rec["mode"] == "test" and rec["ptsl"]


@pytest.mark.parametrize("env,expected", [(None, "test"), ("live", "live"), ("nope", "test")])
def test_tool_audit_mode_follows_env(monkeypatch, make_client, audit_tmp, env, expected):
    monkeypatch.setattr(server, "get_client", lambda: make_client(session_responses()))
    if env is None:
        monkeypatch.delenv("PTMCP_MODE", raising=False)
    else:
        monkeypatch.setenv("PTMCP_MODE", env)

    async def go():
        async with Client(server.mcp) as c:
            await c.call_tool("get_session_overview", {})

    asyncio.run(go())
    rec = json.loads(next(audit_tmp.glob("audit-*.jsonl")).read_text().splitlines()[-1])
    assert rec["mode"] == expected
