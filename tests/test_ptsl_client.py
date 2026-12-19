"""ProToolsClient read paths, enum mapping, no-session handling, reconnect. No Pro Tools needed."""
from __future__ import annotations

import json

import grpc
import pytest

from protools_mcp import ptsl_client as pc
from protools_mcp.ptsl_client import PTSLError, PTSLUnavailable

from conftest import FakeRpcError, command_error, load_fixture, session_responses, track


@pytest.mark.parametrize("raw,human", [
    ("Bit16", "16-bit"), ("Bit24", "24-bit"), ("Bit32Float", "32-bit float"),
    ("BDepth_24", "24-bit"), (3, "24-bit"), (2, "16-bit"), (4, "32-bit float"),
    ("BDepth_Unknown", None), (0, None), (None, None),
])
def test_bit_depth_mapping(raw, human):
    assert pc.human_bit_depth(raw) == human


@pytest.mark.parametrize("raw,human", [
    ("BarsBeats", "Bars|Beats"), ("MinSecs", "Min:Sec"), ("TimeCode", "Timecode"),
    ("FeetFrames", "Feet+Frames"), ("Samples", "Samples"), ("NewThing", "NewThing"), (None, None),
])
def test_counter_format_mapping(raw, human):
    assert pc.human_counter_format(raw) == human


@pytest.mark.parametrize("raw,rate", [("SR_48000", 48000), ("SR_44100", 44100), ("SR_192000", 192000),
                                      (96000, 96000), ("SR_Unknown", None), (None, None)])
def test_sample_rate_mapping(raw, rate):
    assert pc.human_sample_rate(raw) == rate


@pytest.mark.parametrize("raw,human", [
    ("TT_Audio", "audio"), ("TT_Aux", "aux"), ("TT_RoutingFolder", "routing_folder"),
    ("TT_BasicFolder", "basic_folder"), ("TT_Instrument", "instrument"), ("TT_NewKind", "newkind"), (None, "unknown"),
])
def test_track_type_mapping(raw, human):
    assert pc.human_track_type(raw) == human


@pytest.mark.parametrize("raw,human", [("TF_Mono", "mono"), ("TF_Stereo", "stereo"), ("TF_5_1", "5.1"),
                                       ("TF_7_1_4", "7.1.4"), (None, "unknown")])
def test_track_format_mapping(raw, human):
    assert pc.human_track_format(raw) == human


def test_normalize_track_flags_and_folder():
    t = track("Kick", 3, "TT_Audio", "TF_Mono", is_hidden="SetExplicitly", is_inactive="None", is_muted=True)
    t["parent_folder_name"] = "Drums"
    n = pc.normalize_track(t)
    assert n == {"name": "Kick", "index": 3, "id": "{id-3}", "type": "audio", "format": "mono",
                 "timebase": "samples", "color": "#ff000000", "parent_folder": "Drums",
                 "hidden": True, "inactive": False, "muted": True, "soloed": False, "record_armed": False,
                 "selected": False}


def test_session_info(make_client):
    client = make_client(session_responses())
    info = client.session_info()
    assert info == {"name": "demo", "path": r"D:\ptPilot\Sessions\_sandbox\demo\demo.ptx",
                    "sample_rate": 48000, "bit_depth": "24-bit", "counter_format": "Bars|Beats"}
    assert client.ptsl_version == 2026


def test_no_session_is_clean(make_client):
    responses = session_responses()
    for cmd in ("GetSessionName", "GetSessionPath", "GetTrackList"):
        responses[cmd] = command_error()
    client = make_client(responses)
    assert client.session_info() is None
    assert client.session_path() is None
    assert client.track_list() == []


def test_other_ptsl_errors_propagate(make_client):
    responses = session_responses()
    responses["GetSessionName"] = command_error("PT_UnknownError", "boom")
    with pytest.raises(PTSLError, match="boom"):
        make_client(responses).session_info()


def test_track_list_pages_when_total_exceeds_first_reply(make_client):
    tracks = [track(f"T{i}", i) for i in range(1, 4)]
    responses = session_responses(tracks=tracks)
    responses["GetTrackList"] = lambda body: (
        {"pagination_response": {"total": 3}, "track_list": tracks[:2]} if not body
        else {"pagination_response": {"total": 3}, "track_list": tracks[body["pagination_request"]["offset"]:]})
    client = make_client(responses)
    names = [t["name"] for t in client.track_list()]
    assert names == ["T1", "T2", "T3"]
    paged = [b for eng in client.engines for n, b in eng.calls if n == "GetTrackList" and b]
    assert paged[0]["is_filter_list_additive"] is True


def test_reconnects_once_on_grpc_failure(make_client):
    responses = session_responses()
    state = {"n": 0}

    def flaky(_body):
        state["n"] += 1
        if state["n"] == 1:
            raise FakeRpcError(grpc.StatusCode.UNAVAILABLE)
        return {"session_name": "demo"}

    responses["GetSessionName"] = flaky
    client = make_client(responses)
    assert client.session_name() == "demo"
    assert len(client.engines) == 2 and client.engines[0].closed


def test_gives_up_after_second_grpc_failure(make_client):
    responses = session_responses()
    responses["GetSessionName"] = FakeRpcError(grpc.StatusCode.UNAVAILABLE)
    client = make_client(responses)
    with pytest.raises(PTSLUnavailable):
        client.session_name()
    assert len(client.engines) == 2


def test_mutation_not_retried_on_ambiguous_grpc_error(make_client):
    responses = session_responses()
    responses["CreateNewTracks"] = FakeRpcError(grpc.StatusCode.DEADLINE_EXCEEDED)
    client = make_client(responses)
    with pytest.raises(PTSLUnavailable):
        client._raw("CreateNewTracks", {})
    sent = [n for eng in client.engines for n, _ in eng.calls if n == "CreateNewTracks"]
    assert sent == ["CreateNewTracks"]


def test_connect_failure_is_clean(settings):
    def factory(**_kw):
        raise FakeRpcError(grpc.StatusCode.UNAVAILABLE)
    client = pc.ProToolsClient(settings=settings, mode="test", engine_factory=factory)
    with pytest.raises(PTSLUnavailable, match="not reachable"):
        client.session_name()


def test_connect_keeps_stdout_clean(settings, capsys):
    from conftest import FakeEngine

    def factory(**_kw):
        print("Pro Tools Not Ready")  # py-ptsl does this on stdout
        return FakeEngine(session_responses())
    client = pc.ProToolsClient(settings=settings, mode="test", engine_factory=factory)
    client.connect()
    out, err = capsys.readouterr()
    assert out == "" and "Pro Tools Not Ready" in err


def test_audit_records_ptsl_calls(make_client, audit_tmp):
    from protools_mcp import audit
    client = make_client(session_responses())
    with audit.tool_call("t", "test", {"a": 1}):
        client.session_info()
    lines = [json.loads(x) for f in audit_tmp.glob("audit-*.jsonl") for x in f.read_text().splitlines()]
    rec = lines[-1]
    assert rec["tool"] == "t" and rec["ok"] and rec["inputs"] == {"a": 1}
    cmds = [c["cmd"] for c in rec["ptsl"]]
    assert cmds[:2] == ["RegisterConnection", "GetPTSLVersion"] and "GetSessionBitDepth" in cmds
    assert all({"cmd", "ms", "ok"} <= set(c) for c in rec["ptsl"])


def test_audit_records_failure(audit_tmp):
    from protools_mcp import audit
    with pytest.raises(ValueError):
        with audit.tool_call("t", "test"):
            raise ValueError("x")
    rec = json.loads(next(audit_tmp.glob("audit-*.jsonl")).read_text().splitlines()[-1])
    assert rec["ok"] is False and "ValueError" in rec["error"] and "total_ms" in rec


# ---- captured live fixtures (shape checks; skipped if not captured yet)

def test_fixture_shapes_parse(make_client):
    names = ["GetPTSLVersion", "GetSessionName", "GetSessionPath", "GetSessionSampleRate",
             "GetSessionBitDepth", "GetMainCounterFormat", "GetTrackList"]
    responses = {n: load_fixture(n) for n in names}
    if any(v is None for v in responses.values()):
        pytest.skip("fixtures not captured")
    client = make_client(responses)
    info = client.session_info()
    assert info["sample_rate"] in pc.SAMPLE_RATES.values()
    assert info["bit_depth"] in {"16-bit", "24-bit", "32-bit float"}
    assert info["counter_format"] in pc.COUNTER_FORMATS.values()
    tracks = client.track_list()
    assert len(tracks) == len(responses["GetTrackList"]["track_list"])
    assert all(t["type"] in pc.TRACK_TYPES.values() for t in tracks)
    assert all(t["format"] != "unknown" for t in tracks)
