"""Session create/open/save/close: validation, refusals, close_current paths. No Pro Tools."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from protools_mcp import orchestrator, server
from protools_mcp.ptsl_client import PTSLError
from protools_mcp.settings import Settings

from conftest import FIXTURES, command_error, session_responses

MUTATIONS = {"CreateSession", "OpenSession", "CloseSession", "SaveSession", "SaveSessionAs"}


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(sessions_root=str(tmp_path / "Sessions"),
                    sandbox_root=str(tmp_path / "Sessions" / "_sandbox"))


@pytest.fixture
def sandbox(settings) -> Path:
    path = Path(settings.sandbox_root)
    path.mkdir(parents=True)
    return path


@pytest.fixture
def templates(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "Session Templates"
    (root / "Getting Started").mkdir(parents=True)
    (root / "Getting Started" / "Beats.ptxt").write_text("x")
    monkeypatch.setattr(orchestrator, "TEMPLATES_ROOT", root)
    return root


@pytest.fixture
def pro_tools(make_client):
    """A client whose fake Pro Tools tracks which session is open."""
    def _make(open_path: str | Path | None = None, mode: str = "test"):
        state = {"open": str(open_path) if open_path else None}
        responses = session_responses()

        def get_path(_body):
            if state["open"] is None:
                raise command_error()
            return {"session_path": {"path": state["open"]}}

        def get_name(_body):
            if state["open"] is None:
                raise command_error()
            return {"session_name": Path(state["open"]).stem}

        def opens(path):
            state["open"] = str(path)

        responses.update({
            "GetSessionPath": get_path,
            "GetSessionName": get_name,
            "CreateSession": lambda b: opens(
                Path(b["session_location"]) / b["session_name"] / f"{b['session_name']}.ptx"),
            "OpenSession": lambda b: opens(b["session_path"]),
            "SaveSessionAs": lambda b: opens(Path(b["session_location"]) / f"{b['session_name']}.ptx"),
            "CloseSession": lambda b: state.update(open=None),
            "SaveSession": None,
        })
        client = make_client(responses, mode=mode)
        client.state = state
        client.fake = responses
        return client
    return _make


def sent(client) -> list[tuple[str, dict]]:
    return [(n, b) for eng in client.engines for n, b in eng.calls if n in MUTATIONS]


def make_ptx(folder: Path, name: str) -> Path:
    path = folder / name / f"{name}.ptx"
    path.parent.mkdir(parents=True)
    path.write_text("x")
    return path


def refused(code: str, client, fn):
    with pytest.raises(orchestrator.SessionRefused) as exc:
        fn()
    assert exc.value.code == code, str(exc.value)
    assert sent(client) == [], "a refused request must not change anything"


# ---- create

def test_create_sends_the_verified_payload(pro_tools, sandbox):
    client = pro_tools()
    result = orchestrator.create_session(client, name="fx", location=str(sandbox))
    expected = json.loads((FIXTURES / "CreateSession.json").read_text(encoding="utf-8"))["request"]
    expected["session_location"] = str(sandbox.resolve())
    assert sent(client) == [("CreateSession", expected)]
    assert result.session.name == "fx" and result.closed_previous is None


def test_create_from_template_sends_the_verified_payload(pro_tools, sandbox, templates):
    client = pro_tools()
    orchestrator.create_session(client, name="fxt", location=str(sandbox),
                                template=str(templates / "Getting Started" / "Beats.ptxt"))
    expected = json.loads((FIXTURES / "CreateSession_template.json").read_text(encoding="utf-8"))["request"]
    expected["session_location"] = str(sandbox.resolve())
    assert sent(client) == [("CreateSession", expected)]


@pytest.mark.parametrize("bit_depth,file_format,rate,wire", [
    ("16", "aiff", 44100, ("Bit16", "FT_AIFF", "SR_44100")),
    ("32_float", "wav", 192000, ("Bit32Float", "FT_WAVE", "SR_192000")),
])
def test_create_enum_mapping(pro_tools, sandbox, bit_depth, file_format, rate, wire):
    client = pro_tools()
    orchestrator.create_session(client, name="e", location=str(sandbox), bit_depth=bit_depth,
                                file_format=file_format, sample_rate=rate)
    body = sent(client)[0][1]
    assert (body["bit_depth"], body["file_type"], body["sample_rate"]) == wire


@pytest.mark.parametrize("name", ["", "a/b", "a\\b", "..", "x.", " x", "a:b", "a?b", "a\tb"])
def test_bad_names_refused(pro_tools, sandbox, name):
    client = pro_tools()
    refused("INVALID_NAME", client,
            lambda: orchestrator.create_session(client, name=name, location=str(sandbox)))


def test_relative_location_refused(pro_tools, sandbox):
    client = pro_tools()
    refused("INVALID_PATH", client,
            lambda: orchestrator.create_session(client, name="x", location="somewhere"))


def test_existing_folder_refused(pro_tools, sandbox):
    client = pro_tools()
    (sandbox / "taken").mkdir()
    refused("ALREADY_EXISTS", client,
            lambda: orchestrator.create_session(client, name="taken", location=str(sandbox)))


def test_outside_sandbox_refused_in_test_mode(pro_tools, sandbox, tmp_path):
    client = pro_tools()
    for location in (str(tmp_path / "elsewhere"), None):  # None = sessions_root, outside the sandbox
        refused("SANDBOX_VIOLATION", client,
                lambda: orchestrator.create_session(client, name="x", location=location))
    assert not (tmp_path / "elsewhere").exists()


def test_live_mode_defaults_to_sessions_root(pro_tools, settings):
    client = pro_tools(mode="live")
    result = orchestrator.create_session(client, name="real")
    assert Path(result.session.path) == (Path(settings.sessions_root) / "real" / "real.ptx").resolve()


# ---- close_current

def test_non_sandbox_session_open_stops_everything(pro_tools, sandbox, tmp_path):
    theirs = tmp_path / "Real" / "Real.ptx"
    mine = make_ptx(sandbox, "mine")
    client = pro_tools(theirs)
    for choice in ("refuse", "save", "discard"):
        for fn in (
            lambda: orchestrator.create_session(client, name="n", location=str(sandbox), close_current=choice),
            lambda: orchestrator.manage_session(client, action="open", path=str(mine), close_current=choice),
            lambda: orchestrator.manage_session(client, action="save", close_current=choice),
            lambda: orchestrator.manage_session(client, action="close", close_current=choice),
            lambda: orchestrator.manage_session(client, action="save_as", name="copy",
                                                location=str(sandbox)),
        ):
            refused("NON_SANDBOX_SESSION_OPEN", client, fn)
    assert client.state["open"] == str(theirs)


@pytest.mark.parametrize("mode", ["test", "live"])
def test_refuse_names_the_open_session(pro_tools, sandbox, mode):
    open_one = sandbox / "a" / "a.ptx"
    client = pro_tools(open_one, mode=mode)
    with pytest.raises(orchestrator.SessionRefused, match="a.ptx") as exc:
        orchestrator.create_session(client, name="b", location=str(sandbox))
    assert exc.value.code == "SESSION_ALREADY_OPEN"
    assert sent(client) == []


@pytest.mark.parametrize("choice,save", [("save", True), ("discard", False)])
def test_open_session_is_closed_before_create_and_open(pro_tools, sandbox, choice, save):
    other = make_ptx(sandbox, "other")
    client = pro_tools(sandbox / "a" / "a.ptx")
    result = orchestrator.create_session(client, name="b", location=str(sandbox), close_current=choice)
    assert [n for n, _ in sent(client)] == ["CloseSession", "CreateSession"]
    assert sent(client)[0][1] == {"save_on_close": save}
    assert result.closed_previous.endswith("a.ptx")

    orchestrator.manage_session(client, action="open", path=str(other), close_current=choice)
    assert [n for n, _ in sent(client)][2:] == ["CloseSession", "OpenSession"]


def test_failing_request_never_closes_the_open_session(pro_tools, sandbox, templates):
    client = pro_tools(sandbox / "a" / "a.ptx")
    refused("INVALID_TEMPLATE", client, lambda: orchestrator.create_session(
        client, name="b", location=str(sandbox), template_group="Getting Started",
        template_name="Nope", close_current="discard"))
    refused("INVALID_PATH", client, lambda: orchestrator.manage_session(
        client, action="open", path=str(sandbox / "missing.ptx"), close_current="discard"))


# ---- open / save / save_as / close

def test_open_already_open_session_is_a_no_op(pro_tools, sandbox):
    ptx = make_ptx(sandbox, "a")
    client = pro_tools(ptx)
    orchestrator.manage_session(client, action="open", path=str(ptx))
    assert sent(client) == []


def test_save_and_close(pro_tools, sandbox):
    client = pro_tools(sandbox / "a" / "a.ptx")
    orchestrator.manage_session(client, action="save")
    refused_client_calls = len(sent(client))
    with pytest.raises(orchestrator.SessionRefused, match="CLOSE_NEEDS_CHOICE"):
        orchestrator.manage_session(client, action="close")
    assert len(sent(client)) == refused_client_calls
    result = orchestrator.manage_session(client, action="close", close_current="save")
    assert result.session is None and result.closed_previous.endswith("a.ptx")
    refused_now = pytest.raises(orchestrator.SessionRefused, match="NO_SESSION_OPEN")
    with refused_now:
        orchestrator.manage_session(client, action="save")


def test_save_as_makes_a_session_folder(pro_tools, sandbox):
    client = pro_tools(sandbox / "a" / "a.ptx")
    result = orchestrator.manage_session(client, action="save_as", name="b", location=str(sandbox))
    # Pro Tools puts the .ptx straight into session_location for SaveSessionAs.
    assert sent(client)[0][1] == {"session_name": "b", "session_location": str(sandbox.resolve() / "b")}
    assert Path(result.session.path) == sandbox.resolve() / "b" / "b.ptx"


def test_save_as_failure_frees_the_name(pro_tools, sandbox):
    client = pro_tools(sandbox / "a" / "a.ptx")
    client.fake["SaveSessionAs"] = command_error("PT_ReadOnlySession", "read only")
    with pytest.raises(PTSLError):
        orchestrator.manage_session(client, action="save_as", name="b", location=str(sandbox))
    assert not (sandbox / "b").exists()


def test_unexpected_state_is_reported(pro_tools, sandbox):
    client = pro_tools()
    client.fake["CreateSession"] = None  # Pro Tools says OK but nothing opened
    with pytest.raises(RuntimeError, match="UNEXPECTED_STATE"):
        orchestrator.create_session(client, name="x", location=str(sandbox))


# ---- templates and tool surface

def test_template_must_be_installed(templates, tmp_path):
    stray = tmp_path / "Beats.ptxt"
    stray.write_text("x")
    with pytest.raises(orchestrator.SessionRefused, match="INVALID_TEMPLATE"):
        orchestrator.resolve_template(str(stray), None, None)
    with pytest.raises(orchestrator.SessionRefused, match="Getting Started/Beats"):
        orchestrator.resolve_template(None, "Getting Started", "Nope")


def test_template_tool_needs_a_template(templates):
    with pytest.raises(orchestrator.SessionRefused, match="Getting Started/Beats"):
        server.create_session_from_template(name="x")


async def _tools():
    return {t.name: t for t in await server.mcp.list_tools()}


def test_no_way_to_change_sample_rate():
    import asyncio
    tools = asyncio.run(_tools())
    assert {"create_session", "create_session_from_template", "manage_session"} <= set(tools)
    assert not [n for n in tools if "sample_rate" in n]
