"""Mode parsing and the test-mode sandbox guard."""
from __future__ import annotations

import pytest

from protools_mcp.ptsl_client import SandboxViolation, is_read_only, is_under
from protools_mcp.settings import parse_mode

from conftest import SANDBOX, session_responses

OUTSIDE = r"E:\Music\Song\Song.ptx"


@pytest.mark.parametrize("value,expected", [
    (None, "test"), ("", "test"), ("test", "test"), ("live", "live"), ("LIVE", "live"),
    (" Live ", "live"), ("lives", "test"), ("1", "test"), ("true", "test"), ("production", "test"),
])
def test_parse_mode(value, expected):
    assert parse_mode(value) == expected


@pytest.mark.parametrize("path,inside", [
    (SANDBOX + r"\demo\demo.ptx", True),
    (SANDBOX, True),
    (SANDBOX + "\\", True),
    (SANDBOX.lower() + r"\demo\demo.ptx", True),                       # PTSL lowercase drive / case
    (SANDBOX.upper() + r"\DEMO\DEMO.PTX", True),
    ("d" + SANDBOX[1:] + r"\a\b.ptx", True),
    (SANDBOX.replace("\\", "/") + "/demo/demo.ptx", True),             # forward slashes
    (SANDBOX + r"\demo\..\other\x.ptx", True),                         # .. that stays inside
    (SANDBOX + r"\..\real\x.ptx", False),                              # .. that escapes
    (SANDBOX + r"\demo\..\..\x.ptx", False),
    (SANDBOX + r"_evil\x.ptx", False),                                 # sibling with shared prefix
    (r"D:\ptPilot\Sessions\x.ptx", False),                 # parent of the sandbox
    (OUTSIDE, False),
    (r"C:\_sandbox\x.ptx", False),
])
def test_is_under(path, inside):
    assert is_under(path, SANDBOX) is inside


@pytest.mark.parametrize("root", [SANDBOX, SANDBOX + "\\", SANDBOX.lower(), SANDBOX + r"\demo\.."])
def test_is_under_root_spellings(root):
    assert is_under(SANDBOX + r"\demo\demo.ptx", root)


def test_read_only_classification():
    assert is_read_only("GetTrackList")
    assert is_read_only("GetSessionPath")
    assert is_read_only("HostReadyCheck")
    for cmd in ("CreateNewTracks", "SelectTracksByName", "CloseSession", "SaveSession",
                "DeleteTracks", "Undo", "SetTimelineSelection", "Spot"):
        assert not is_read_only(cmd), cmd


def test_guard_allows_sandbox_session(make_client):
    make_client(session_responses(SANDBOX + r"\demo\demo.ptx")).assert_mutable()


def test_guard_allows_lowercase_drive_from_ptsl(make_client):
    path = "d" + SANDBOX[1:] + r"\demo\demo.ptx"
    make_client(session_responses(path)).assert_mutable()


def test_guard_refuses_outside_session(make_client):
    with pytest.raises(SandboxViolation, match="outside the sandbox"):
        make_client(session_responses(OUTSIDE)).assert_mutable()


def test_guard_refuses_escape(make_client):
    with pytest.raises(SandboxViolation):
        make_client(session_responses(SANDBOX + r"\..\x\x.ptx")).assert_mutable()


def test_guard_no_session_no_target_refused(make_client):
    from conftest import command_error
    responses = session_responses()
    responses["GetSessionPath"] = command_error()
    with pytest.raises(SandboxViolation, match="no session"):
        make_client(responses).assert_mutable()


def test_guard_no_session_target_inside_ok(make_client):
    from conftest import command_error
    responses = session_responses()
    responses["GetSessionPath"] = command_error()
    make_client(responses).assert_mutable(target=SANDBOX + r"\new\new.ptx")


def test_guard_target_outside_refused_even_if_session_inside(make_client):
    with pytest.raises(SandboxViolation):
        make_client(session_responses()).assert_mutable(target=r"D:\ptPilot\Sessions\new.ptx")


def test_guard_live_mode_allows_anything_without_ptsl_calls(make_client):
    client = make_client(session_responses(OUTSIDE), mode="live")
    client.assert_mutable(target=OUTSIDE)
    assert client.engines == []  # no connection was needed


def test_mutating_raw_call_blocked_before_reaching_ptsl(make_client):
    responses = session_responses(OUTSIDE)
    responses["CreateNewTracks"] = {"created": True}
    client = make_client(responses)
    with pytest.raises(SandboxViolation):
        client._raw("CreateNewTracks", {"number_of_tracks": 1})
    sent = [name for eng in client.engines for name, _ in eng.calls]
    assert "CreateNewTracks" not in sent


def test_mutating_raw_call_allowed_in_sandbox(make_client):
    responses = session_responses()
    responses["CreateNewTracks"] = {"created": True}
    client = make_client(responses)
    assert client._raw("CreateNewTracks", {"number_of_tracks": 1}) == {"created": True}


def test_mutating_engine_call_is_guarded_too(make_client):
    client = make_client(session_responses(OUTSIDE))
    called = []
    with pytest.raises(SandboxViolation):
        client._call("SaveSession", lambda eng: called.append(1))
    assert called == []
