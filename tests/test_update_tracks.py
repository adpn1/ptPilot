"""update_tracks: state changes, unknown names, delete token flow. No Pro Tools."""
from __future__ import annotations

import pytest

from protools_mcp import orchestrator as orch
from protools_mcp.orchestrator import ConfirmTokens, TrackRefused

from conftest import session_responses, track

PATH = r"D:\ptPilot\Sessions\_sandbox\demo\demo.ptx"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def tokens():
    clock = Clock()
    store = ConfirmTokens(clock=clock)
    store.clock_obj = clock
    return store


def tracks():
    kid = track("Kick", 5)
    kid["parent_folder_name"] = "Drums"
    return [track("Audio 01", 1), track("Audio 02", 2), track("Drums", 3, type_="TT_RoutingFolder"),
            track("FX", 4, type_="TT_Aux"), kid]


def mutations(client):
    return [(n, b) for n, b in client.engines[0].calls if not n.startswith("Get")]


def test_states_applied_in_order(make_client):
    r = session_responses(tracks=tracks())
    client = make_client(r)
    res = orch.update_tracks(client, ["Audio 01", "Audio 02"], inactive=True, mute=True, hidden=False)
    assert mutations(client) == [
        ("SetTrackMuteState", {"track_names": ["Audio 01", "Audio 02"], "enabled": True}),
        ("SetTrackHiddenState", {"track_names": ["Audio 01", "Audio 02"], "enabled": False}),
        ("SetTrackInactiveState", {"track_names": ["Audio 01", "Audio 02"], "enabled": True}),
    ]
    assert res.applied == ["mute=on", "hidden=off", "inactive=on"]
    assert [t.name for t in res.tracks] == ["Audio 01", "Audio 02"]


def test_reactivate_first(make_client):
    client = make_client(session_responses(tracks=tracks()))
    orch.update_tracks(client, ["Audio 01"], inactive=False, solo=True)
    assert [n for n, _ in mutations(client)] == ["SetTrackInactiveState", "SetTrackSoloState"]


def test_unknown_name_fails_batch(make_client):
    client = make_client(session_responses(tracks=tracks()))
    with pytest.raises(TrackRefused) as e:
        orch.update_tracks(client, ["Audio 01", "audio 02", "Nope"], mute=True)
    assert e.value.code == "UNKNOWN_TRACKS" and e.value.names == ["audio 02", "Nope"]
    assert mutations(client) == []


def test_record_arm_type_check(make_client):
    client = make_client(session_responses(tracks=tracks()))
    with pytest.raises(TrackRefused) as e:
        orch.update_tracks(client, ["Audio 01", "FX"], record_arm=True)
    assert e.value.code == "CANNOT_RECORD_ARM" and mutations(client) == []


def test_nothing_to_do_and_token_without_delete(make_client):
    client = make_client(session_responses(tracks=tracks()))
    with pytest.raises(TrackRefused) as e:
        orch.update_tracks(client, ["Audio 01"])
    assert e.value.code == "NOTHING_TO_DO"
    with pytest.raises(TrackRefused) as e:
        orch.update_tracks(client, ["Audio 01"], mute=True, confirm_token="x")
    assert e.value.code == "TOKEN_WITHOUT_DELETE"


def test_refused_outside_sandbox(make_client):
    client = make_client(session_responses(path=r"E:\Music\x\x.ptx", tracks=tracks()))
    with pytest.raises(orch.SessionRefused) as e:
        orch.update_tracks(client, ["Audio 01"], mute=True)
    assert e.value.code == "NON_SANDBOX_SESSION_OPEN"


# ---- delete: two steps

def _delete_client(make_client, state):
    r = session_responses(tracks=state)

    def delete(body):
        state[:] = [t for t in state if t["name"] not in body["track_names"]]
        r["GetTrackList"] = {"pagination_response": {"total": len(state)}, "track_list": list(state)}
        return {"success_count": len(body["track_names"])}

    r["DeleteTracks"] = delete
    return make_client(r)


def test_delete_needs_token_then_executes(make_client, tokens):
    state = tracks()
    client = _delete_client(make_client, state)
    step1 = orch.update_tracks(client, ["Audio 02", "Drums"], delete=True, tokens=tokens)
    assert step1.confirm_token and step1.expires_in_s == 300
    assert "CANNOT be undone" in step1.plan and "kept and move out of the folder: Kick." in step1.plan
    assert mutations(client) == []

    step2 = orch.update_tracks(client, ["Drums", "Audio 02"], delete=True,
                               confirm_token=step1.confirm_token, tokens=tokens)
    assert step2.deleted == ["Drums", "Audio 02"]
    assert mutations(client) == [("DeleteTracks", {"track_names": ["Drums", "Audio 02"]})]
    assert [t["name"] for t in state] == ["Audio 01", "FX", "Kick"]


def test_token_single_use(make_client, tokens):
    client = _delete_client(make_client, tracks())
    tok = orch.update_tracks(client, ["FX"], delete=True, tokens=tokens).confirm_token
    orch.update_tracks(client, ["FX"], delete=True, confirm_token=tok, tokens=tokens)
    with pytest.raises(TrackRefused) as e:
        orch.update_tracks(client, ["Audio 01"], delete=True, confirm_token=tok, tokens=tokens)
    assert e.value.code == "CONFIRM_TOKEN_REQUIRED"


def test_token_expiry(make_client, tokens):
    client = _delete_client(make_client, tracks())
    tok = orch.update_tracks(client, ["FX"], delete=True, tokens=tokens).confirm_token
    tokens.clock_obj.t += 301
    with pytest.raises(TrackRefused) as e:
        orch.update_tracks(client, ["FX"], delete=True, confirm_token=tok, tokens=tokens)
    assert e.value.code == "CONFIRM_TOKEN_REQUIRED" and mutations(client) == []


def test_token_bound_to_names(make_client, tokens):
    client = _delete_client(make_client, tracks())
    tok = orch.update_tracks(client, ["FX"], delete=True, tokens=tokens).confirm_token
    with pytest.raises(TrackRefused) as e:
        orch.update_tracks(client, ["Audio 01"], delete=True, confirm_token=tok, tokens=tokens)
    assert e.value.code == "CONFIRM_TOKEN_REQUIRED" and mutations(client) == []


def test_token_bound_to_session():
    store = ConfirmTokens(clock=Clock())
    tok = store.issue(PATH, ["FX"], "fp")
    with pytest.raises(TrackRefused) as e:
        store.redeem(tok, PATH.replace("demo", "other"), ["FX"], "fp")
    assert e.value.code == "CONFIRM_TOKEN_REQUIRED"
    tok = store.issue(PATH, ["FX"], "fp")
    store.redeem(tok, PATH.upper(), ["FX"], "fp")  # path case does not matter on Windows


def test_token_rejected_when_track_list_changed(make_client, tokens):
    state = tracks()
    client = _delete_client(make_client, state)
    tok = orch.update_tracks(client, ["FX"], delete=True, tokens=tokens).confirm_token
    state.append(track("New", 5))
    with pytest.raises(TrackRefused) as e:
        orch.update_tracks(client, ["FX"], delete=True, confirm_token=tok, tokens=tokens)
    assert e.value.code == "CONFIRM_TOKEN_REQUIRED" and mutations(client) == []


def test_delete_cannot_mix(make_client, tokens):
    client = _delete_client(make_client, tracks())
    with pytest.raises(TrackRefused) as e:
        orch.update_tracks(client, ["FX"], delete=True, mute=True, tokens=tokens)
    assert e.value.code == "DELETE_ALONE"
