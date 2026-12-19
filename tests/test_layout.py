"""build_track_layout: enum layer, planner ordering, naming, collisions, colours, dry_run. No Pro Tools."""
from __future__ import annotations

import json

import pytest
from ptsl import PTSL_pb2 as pt

from protools_mcp import orchestrator as orch
from protools_mcp.orchestrator import TrackRefused, plan_layout
from protools_mcp.ptsl_client import command_id
from protools_mcp.schemas import TIMEBASE_ARGS, TRACK_FORMAT_ARGS, TRACK_TYPE_ARGS, TrackGroup

from conftest import FIXTURES, session_responses, track

PALETTE = ["#" + c[-6:].upper() for c in
           json.loads((FIXTURES / "GetColorPalette.json").read_text())["response"]["color_list"]]

GATE = [
    TrackGroup(name="Audio", count=10, type="audio", format="stereo", color="blue"),
    TrackGroup(name="Lead_Vox", type="audio", format="mono", color="red"),
    TrackGroup(name="Drum Bus", type="routing_folder", format="stereo", color="orange"),
    TrackGroup(name="Kick", type="audio", format="mono", folder="Drum Bus", color="orange"),
]


# ---- enum layer

@pytest.mark.parametrize("table,enum", [(TRACK_TYPE_ARGS, "TrackType"), (TRACK_FORMAT_ARGS, "TrackFormat"),
                                        (TIMEBASE_ARGS, "TrackTimebase")])
def test_enum_names_exist_in_ptsl(table, enum):
    names = pt.DESCRIPTOR.enum_types_by_name[enum].values_by_name
    assert all(v in names for v in table.values())


def test_new_commands_resolve_via_cid_prefix():
    for name in ("SetTrackColor", "GetColorPalette", "SetTrackTimebase", "DeleteTracks",
                 "SetTrackMainOutputAssignments", "CreateNewTracks"):
        assert command_id(name) > 0
    assert "SetTrackColor" not in pt.CommandId.keys()  # only CId_SetTrackColor exists


# ---- naming

def test_zero_pad_names():
    assert orch.group_names(TrackGroup(name="Audio", count=10)) == [f"Audio {i:02d}" for i in range(1, 11)]
    assert orch.group_names(TrackGroup(name="Audio", count=3, zero_pad=False)) == ["Audio 1", "Audio 2", "Audio 3"]
    assert orch.group_names(TrackGroup(name="Vox", count=120))[0] == "Vox 001"
    assert orch.group_names(TrackGroup(name="Lead_Vox")) == ["Lead_Vox"]


def test_temp_names_match_pro_tools_numbering():
    # Verified live: count>1 -> "<name> 1".."<name> N"; count 1 -> the name itself.
    assert orch.temp_names(0, 3) == ["ptmcp_tmp_0 1", "ptmcp_tmp_0 2", "ptmcp_tmp_0 3"]
    assert orch.temp_names(4, 1) == ["ptmcp_tmp_4"]


# ---- planner ordering

def test_plan_order_creates_then_renames_then_colors():
    plan = plan_layout(GATE, [], PALETTE)
    steps = [a.step for a in plan.actions]
    assert steps == ["create"] * 4 + ["rename"] * 13 + ["color"] * 4
    creates = [a.body for a in plan.actions if a.step == "create"]
    assert [c["track_type"] for c in creates] == ["TT_Audio", "TT_Audio", "TT_RoutingFolder", "TT_Audio"]
    # folder exists (under its temp name) before the child goes into it
    assert creates[3]["insertion_point_position"] == "TIPoint_Last"
    assert creates[3]["insertion_point_track_name"] == "ptmcp_tmp_2"
    assert plan.created == [f"Audio {i:02d}" for i in range(1, 11)] + ["Lead_Vox", "Drum Bus", "Kick"]
    renames = [a.body for a in plan.actions if a.step == "rename"]
    assert renames[0] == {"current_name": "ptmcp_tmp_0 1", "new_name": "Audio 01"}
    assert renames[10] == {"current_name": "ptmcp_tmp_1", "new_name": "Lead_Vox"}


def test_plan_has_no_routing_and_warns():
    plan = plan_layout(GATE, [], PALETTE)
    assert not any(a.command == "SetTrackMainOutputAssignments" for a in plan.actions)
    assert any("Kick" in w and "Drum Bus" in w and "main output" in w for w in plan.warnings)


def test_formats_and_timebases():
    groups = [TrackGroup(name="M", type="midi"), TrackGroup(name="F", type="basic_folder"),
              TrackGroup(name="I", type="instrument"), TrackGroup(name="A", type="aux", timebase="ticks")]
    creates = [a.body for a in plan_layout(groups, [], PALETTE).actions if a.step == "create"]
    assert [c["track_format"] for c in creates] == ["TF_None", "TF_None", "TF_Stereo", "TF_Stereo"]
    assert [c["track_timebase"] for c in creates] == ["TTB_Ticks", "TTB_Samples", "TTB_Ticks", "TTB_Ticks"]


def test_existing_folder_target():
    existing = [orch_track("Drums", "routing_folder")]
    plan = plan_layout([TrackGroup(name="Snare", folder="Drums")], existing, PALETTE)
    assert plan.actions[0].body["insertion_point_track_name"] == "Drums"


def test_unknown_or_later_folder_refused():
    with pytest.raises(TrackRefused) as e:
        plan_layout([TrackGroup(name="Kick", folder="Drum Bus"),
                     TrackGroup(name="Drum Bus", type="routing_folder")], [], PALETTE)
    assert e.value.code == "UNKNOWN_FOLDER"
    with pytest.raises(TrackRefused):  # an audio track is not a folder
        plan_layout([TrackGroup(name="Kick", folder="Bass")], [orch_track("Bass", "audio")], PALETTE)


# ---- collisions

def orch_track(name, type_="audio"):
    return {"name": name, "type": type_, "id": name}


def test_collision_fails_whole_batch():
    with pytest.raises(TrackRefused) as e:
        plan_layout(GATE, [orch_track("Audio 03"), orch_track("lead_vox")], PALETTE)
    assert e.value.code == "NAME_COLLISION"
    assert e.value.names == ["Audio 03", "Lead_Vox"]


def test_collision_suffix_mode():
    plan = plan_layout(GATE, [orch_track("Audio 03"), orch_track("Lead_Vox"), orch_track("Lead_Vox_2")],
                       PALETTE, on_conflict="suffix")
    assert plan.renamed_for_conflict == {"Audio 03": "Audio 03_2", "Lead_Vox": "Lead_Vox_3"}
    assert "Audio 03_2" in plan.created and "Lead_Vox_3" in plan.created
    assert any("Lead_Vox_3" in w for w in plan.warnings)


def test_duplicate_names_in_batch_refused():
    with pytest.raises(TrackRefused) as e:
        plan_layout([TrackGroup(name="Audio", count=2, zero_pad=False), TrackGroup(name="Audio 2")], [], PALETTE)
    assert e.value.code == "DUPLICATE_NAMES"


def test_temp_prefix_in_session_refused():
    with pytest.raises(TrackRefused) as e:
        plan_layout(GATE, [orch_track("ptmcp_tmp_0")], PALETTE)
    assert e.value.code == "TEMP_NAME_IN_USE"


# ---- colours

def test_nearest_palette_index_exact_and_near():
    assert orch.nearest_palette_index(PALETTE[0], PALETTE) == 1  # 1-based (verified: 0 is rejected)
    assert orch.nearest_palette_index(PALETTE[68], PALETTE) == 69
    assert orch.nearest_palette_index("#BC000E", PALETTE) == 8  # ~ "#BC000D"


def test_named_colors_land_on_sensible_swatches():
    def rgb(name):
        return orch._hex_rgb(PALETTE[orch.nearest_palette_index(orch.resolve_color(name), PALETTE) - 1])
    r, g, b = rgb("red")
    assert r > 150 and g < 60 and b < 60
    r, g, b = rgb("blue")
    assert b > 150 and r < 80
    r, g, b = rgb("green")
    assert g > 120 and r < 100 and b < 100


def test_color_map_override_and_unknown():
    assert orch.resolve_color("Brand", {"brand": "#123456"}) == "#123456"
    assert orch.resolve_color("#abcdef") == "#ABCDEF"
    with pytest.raises(TrackRefused) as e:
        orch.resolve_color("chartreuse-ish")
    assert e.value.code == "UNKNOWN_COLOR"


# ---- executor against the fake engine

def _layout_responses(existing=None):
    r = session_responses(tracks=existing or [])
    r["GetColorPalette"] = json.loads((FIXTURES / "GetColorPalette.json").read_text())["response"]
    made: list[str] = []

    def create(body):
        n = body["number_of_tracks"]
        names = [body["track_name"]] if n == 1 else [f"{body['track_name']} {i}" for i in range(1, n + 1)]
        made.extend(names)
        return {"number_of_tracks": n, "created_track_names": names, "created_track_ids": names}

    r["CreateNewTracks"] = create
    r["RenameTargetTrack"] = None
    r["SetTrackColor"] = {"success_count": 1}
    return r


def test_dry_run_equals_executed_plan(make_client):
    client = make_client(_layout_responses())
    dry = orch.build_track_layout(client, GATE, dry_run=True)
    assert dry.dry_run is True
    assert not any(name not in {"GetPTSLVersion", "GetSessionPath", "GetTrackList", "GetColorPalette"}
                   for name, _ in client.engines[0].calls)

    client2 = make_client(_layout_responses())
    real = orch.build_track_layout(client2, GATE)
    sent = [(n, b) for n, b in client2.engines[0].calls if not n.startswith("Get")]
    assert [(a.command, a.body) for a in dry.actions] == sent
    assert real.actions == dry.actions and real.dry_run is False


def test_execute_uses_names_pro_tools_returned(make_client):
    r = _layout_responses()

    def create(body):  # Pro Tools numbered differently than predicted
        n = body["number_of_tracks"]
        names = [f"{body['track_name']} {i}" for i in range(5, 5 + n)]
        return {"created_track_names": names}

    r["CreateNewTracks"] = create
    client = make_client(r)
    orch.build_track_layout(client, [TrackGroup(name="Pad", count=2)])
    renames = [b for n, b in client.engines[0].calls if n == "RenameTargetTrack"]
    assert renames == [{"current_name": "ptmcp_tmp_0 5", "new_name": "Pad 01"},
                       {"current_name": "ptmcp_tmp_0 6", "new_name": "Pad 02"}]


def test_missing_after_build_is_warned(make_client):
    client = make_client(_layout_responses())
    res = orch.build_track_layout(client, [TrackGroup(name="Solo")])
    assert any("missing" in w and "Solo" in w for w in res.warnings)  # fake track list never changes


def test_layout_refused_outside_sandbox(make_client):
    client = make_client(session_responses(path=r"E:\Music\song\song.ptx"))
    with pytest.raises(orch.SessionRefused) as e:
        orch.build_track_layout(client, GATE)
    assert e.value.code == "NON_SANDBOX_SESSION_OPEN"
    # dry run is read-only and allowed anywhere
    client = make_client({**session_responses(path=r"E:\Music\song\song.ptx"),
                          "GetColorPalette": {"color_list": ["#ff2c00fc"]}})
    assert orch.build_track_layout(client, GATE, dry_run=True).dry_run


def test_collision_against_live_track_list(make_client):
    client = make_client(_layout_responses([track("Lead_Vox", 1)]))
    with pytest.raises(TrackRefused) as e:
        orch.build_track_layout(client, GATE)
    assert e.value.names == ["Lead_Vox"]
    assert not any(n == "CreateNewTracks" for n, _ in client.engines[0].calls)
