"""timeline.py: markers, selection edits and spotting against the FakeEngine (no Pro Tools)."""
from __future__ import annotations

import pytest
from conftest import SANDBOX, session_responses, track
from test_timing import fake_convert

from protools_mcp import server, timeline
from protools_mcp.schemas import MarkerSpec, Placement
from protools_mcp.timeline import TimelineRefused

MUTATING = {"CreateMemoryLocation", "EditMemoryLocation", "ImportAudioToClipList", "SpotClipsByID",
            "SelectTracksByName", "SetTimelineSelection", "DuplicateSelection", "RepeatSelection",
            "ConsolidateClip", "CreateFadesBasedOnPreset"}

ROWS = {
    "kick44_mono": {"id": "kick44_mono", "abs_path": r"E:\lib\Soft Kick.wav", "sample_rate": 44100,
                    "channels": 1, "exists": True},
    "kick48_st": {"id": "kick48_st", "abs_path": r"E:\lib\Kick 16.wav", "sample_rate": 48000,
                  "channels": 2, "exists": True},
    "gone": {"id": "gone", "abs_path": r"E:\lib\gone.wav", "sample_rate": 48000, "channels": 1, "exists": False},
}


class World:
    """Stateful fake Pro Tools: tracks, selection, markers, clip list."""

    def __init__(self, path=SANDBOX + r"\demo\demo.ptx", spill: bool = False):
        self.tracks = [track("Click 1", 1, "TT_Aux", "TF_Mono"), track("Kick St", 2, "TT_Audio", "TF_Stereo"),
                       track("Snare M", 3, "TT_Audio", "TF_Mono")]
        self.selected: list[str] = []
        self.sel = (0, 0)
        self.markers: list[dict] = []
        self.clips: list[dict] = []
        self.spill = spill
        self.n = 0
        conv = fake_convert()
        r = session_responses(path=path)
        r.update({
            "GetTrackList": self.track_list,
            "GetTimeAsType": lambda b: {"converted_location": {"location": conv(
                b["location"]["location"], b["location"]["time_type"], b["time_type"])}},
            "GetMemoryLocations": lambda b: {"memory_locations": [dict(m) for m in self.markers]},
            "CreateMemoryLocation": self.create_marker,
            "EditMemoryLocation": self.edit_marker,
            "GetTimelineSelection": lambda b: {"in_time": str(self.sel[0]), "out_time": str(self.sel[1])},
            "SelectTracksByName": self.select_tracks,
            "SetTimelineSelection": self.set_sel,
            "ImportAudioToClipList": self.import_audio,
            "GetClipList": lambda b: {"clip_list": self.clips},
            "SpotClipsByID": self.spot,
            "DuplicateSelection": lambda b: None,
            "RepeatSelection": lambda b: None,
            "CreateFadesBasedOnPreset": lambda b: None,
        })
        self.responses = r

    def track_list(self, body):
        out = []
        for t in self.tracks:
            t = dict(t)
            t["track_attributes"] = dict(t["track_attributes"],
                                         is_selected="SetExplicitly" if t["name"] in self.selected else "None")
            out.append(t)
        return {"pagination_response": {"total": len(out)}, "track_list": out}

    def create_marker(self, body):
        m = dict(body, number=body.get("number") or len(self.markers) + 1, color_index=body.get("color_index", 13))
        self.markers.append(m)

    def edit_marker(self, body):
        for i, m in enumerate(self.markers):
            if m["number"] == body["number"]:
                self.markers[i] = dict(body, color_index=body.get("color_index", 12))

    def select_tracks(self, body):
        self.selected = list(body["track_names"])
        return {}

    def set_sel(self, body):
        self.sel = (int(body["in_time"]), int(body["out_time"]))

    def import_audio(self, body):
        entries = []
        for f in body["file_list"]:
            self.n += 1
            stem = f.rsplit("\\", 1)[-1].rsplit(".", 1)[0]
            stereo = "Kick 16" in f
            ids = [f"c{self.n}L", f"c{self.n}R"] if stereo else [f"c{self.n}"]
            for cid in ids:
                self.clips.append({"clip_id": cid, "clip_full_name": stem + (f".{cid[-1]}" if stereo else "")})
            entries.append({"original_input_path": f[0].lower() + f[1:], "destination_file_list": [
                {"file_id": f"f{self.n}", "file_path": rf"{SANDBOX}\demo\Audio Files\{stem}.wav",
                 "clip_id_list": ids}]})
        return {"file_list": entries, "failure_list": []}

    def spot(self, body):
        t = next(t for t in self.tracks if t["name"] == body["dst_track_name"])
        dest = body["dst_track_name"]
        if self.spill and t["format"] == "TF_Stereo" and len(body["src_clips"]) == 1:
            dest = "Snare M"
        start = int(body["dst_location_data"]["location"]["location"])
        self.selected, self.sel = [dest], (start, start + 9999)


@pytest.fixture
def world():
    return World()


@pytest.fixture
def client(make_client, world):
    return make_client(world.responses)


def calls(client, names=MUTATING):
    return [(c, b) for e in client.engines for c, b in e.calls if c in names]


# ---------------------------------------------------------------- spotting

def test_spot_dry_run_plan(client):
    hits = [Placement(sample_id="kick44_mono", track="Kick St", position="1|1|000"),
            Placement(sample_id="kick48_st", track="Kick St", position="2|1|000"),
            Placement(sample_id="kick44_mono", track="Snare M", position="1|3|480")]
    res = timeline.spot_audio_hits(client, hits, dry_run=True, lookup=ROWS.get)
    assert res.dry_run and res.ok
    assert [(i.sample_id, i.operation, i.copies) for i in res.imports] == [
        ("kick44_mono", "convert", 2), ("kick48_st", "copy", 1)]
    assert [h.samples for h in res.hits] == [0, 96000, 60000]
    assert [h.position for h in res.hits] == ["1|1|000", "2|1|000", "1|3|480"]
    assert all(h.ok is None for h in res.hits)
    assert res.warnings and "kick44_mono" in res.warnings[0]
    assert calls(client) == []


def test_spot_unknown_ids_fail_whole_batch(client):
    hits = [Placement(sample_id="kick48_st", track="Kick St", position="1|1|000"),
            Placement(sample_id="nope_b", track="Kick St", position="2|1|000"),
            Placement(sample_id="nope_a", track="Kick St", position="3|1|000")]
    with pytest.raises(TimelineRefused) as e:
        timeline.spot_audio_hits(client, hits, lookup=ROWS.get)
    assert e.value.code == "UNKNOWN_SAMPLE" and "nope_a, nope_b" in str(e.value)
    assert calls(client) == []


def test_spot_missing_file_fails(client):
    with pytest.raises(TimelineRefused) as e:
        timeline.spot_audio_hits(client, [Placement(sample_id="gone", track="Snare M", position=0)],
                                 time_format="samples", lookup=ROWS.get)
    assert e.value.code == "MISSING_FILE"
    assert calls(client) == []


@pytest.mark.parametrize("track_name,code_part", [("Snare M", "is stereo but"), ("Click 1", "not audio"),
                                                  ("Nope", "no track named")])
def test_spot_track_problems_refused(client, track_name, code_part):
    with pytest.raises(TimelineRefused) as e:
        timeline.spot_audio_hits(client, [Placement(sample_id="kick48_st", track=track_name, position="1|1")],
                                 lookup=ROWS.get)
    assert e.value.code == "SPOT_REFUSED" and code_part in str(e.value)
    assert calls(client) == []


def test_spot_bad_position_refused(client):
    with pytest.raises(TimelineRefused) as e:
        timeline.spot_audio_hits(client, [Placement(sample_id="kick48_st", track="Kick St", position="9:1")],
                                 lookup=ROWS.get)
    assert e.value.code == "BAD_POSITION"


def test_spot_runs_imports_once_and_verifies(client, world):
    hits = [Placement(sample_id="kick48_st", track="Kick St", position="1|1|000"),
            Placement(sample_id="kick48_st", track="Kick St", position="3|1|000"),
            Placement(sample_id="kick44_mono", track="Kick St", position="2|1|000"),
            Placement(sample_id="kick44_mono", track="Snare M", position="2|3|000")]
    res = timeline.spot_audio_hits(client, hits, lookup=ROWS.get)
    assert res.ok, [h.error for h in res.hits]
    imports = [b for c, b in calls(client, {"ImportAudioToClipList"})]
    assert [(b["file_list"], b["audio_operations"]) for b in imports] == [
        ([r"E:\lib\Kick 16.wav"], "CopyAudio"), ([r"E:\lib\Soft Kick.wav"], "ConvertAudio"),
        ([r"E:\lib\Soft Kick.wav"], "ConvertAudio")]
    assert all(b["destination_path"] == SANDBOX + r"\demo\Audio Files" for b in imports)
    spots = [b for c, b in calls(client, {"SpotClipsByID"})]
    assert [s["src_clips"] for s in spots] == [["c1L", "c1R"], ["c1L", "c1R"], ["c2", "c3"], ["c2"]]
    assert [s["dst_location_data"]["location"] for s in spots][1] == {"location": "192000", "time_type": "TLType_Samples"}
    assert [(h.landed_samples, h.landed_track) for h in res.hits] == [
        (0, "Kick St"), (192000, "Kick St"), (96000, "Kick St"), (144000, "Snare M")]


def test_spot_reports_misplaced_hit(make_client):
    w = World()
    client = make_client(w.responses)
    w.responses["SpotClipsByID"] = lambda b: w.__dict__.update(selected=["Snare M"], sel=(5, 10))
    res = timeline.spot_audio_hits(client, [Placement(sample_id="kick48_st", track="Kick St", position=0)],
                                   time_format="samples", lookup=ROWS.get)
    assert not res.ok
    assert res.hits[0].landed_track == "Snare M" and "expected 0 on Kick St" in res.hits[0].error


def test_spot_refused_outside_sandbox(make_client):
    w = World(path=r"E:\Real\song\song.ptx")
    client = make_client(w.responses)
    hits = [Placement(sample_id="kick48_st", track="Kick St", position="1|1")]
    with pytest.raises(Exception) as e:
        timeline.spot_audio_hits(client, hits, lookup=ROWS.get)
    assert "NON_SANDBOX_SESSION_OPEN" in str(e.value)
    assert timeline.spot_audio_hits(client, hits, dry_run=True, lookup=ROWS.get).dry_run
    assert calls(client) == []


# ---------------------------------------------------------------- markers

def test_markers_create_and_list(client, world):
    res = timeline.manage_markers(client, "create", [MarkerSpec(name="Intro", position="1|1|000"),
                                                     MarkerSpec(name="Hook", position="9|1")])
    bodies = [b for c, b in calls(client, {"CreateMemoryLocation"})]
    assert bodies[1] == {"name": "Hook", "start_time": "9|1|000", "end_time": "9|1|000",
                         "reference": "MLR_BarBeat", "time_properties": "TP_Marker", "location": "MLC_MainRuler"}
    assert [(m.name, m.position, m.samples) for m in res.markers] == [("Intro", "1|1|000", 0), ("Hook", "9|1|000", 768000)]
    listed = timeline.manage_markers(client, "list", time_format="samples")
    assert [(m.number, m.position) for m in listed.markers] == [(1, "0"), (2, "768000")]


def test_markers_samples_are_absolute(client):
    timeline.manage_markers(client, "create", [MarkerSpec(name="Abs", position=48000)], time_format="samples")
    body = calls(client, {"CreateMemoryLocation"})[0][1]
    assert body["reference"] == "MLR_Absolute" and body["start_time"] == "48000"


def test_markers_create_refuses_duplicates(client, world):
    world.markers.append({"number": 1, "name": "Intro", "start_time": "    1| 1| 000", "reference": "MLR_BarBeat",
                          "time_properties": "TP_Marker"})
    with pytest.raises(TimelineRefused) as e:
        timeline.manage_markers(client, "create", [MarkerSpec(name="Intro", position="2|1"),
                                                   MarkerSpec(name="X", position="2|1", number=1),
                                                   MarkerSpec(name="NoPos")])
    msg = str(e.value)
    assert "already exists" in msg and "number 1 is taken" in msg and "needs a position" in msg
    assert calls(client) == []


def test_markers_edit_sends_full_body_keeps_colour(client, world):
    world.markers.append({"number": 7, "name": "Old", "start_time": "    3| 2| 480", "end_time": "    3| 2| 480",
                          "reference": "MLR_BarBeat", "time_properties": "TP_Marker", "location": "MLC_MainRuler",
                          "comments": "hi", "color_index": 3,
                          "general_properties": {"zoom_settings": False, "window_configuration_index": 0,
                                                 "window_configuration_name": "(none)"}})
    res = timeline.manage_markers(client, "edit", [MarkerSpec(name="Old", new_name="New", position="4|1")])
    body = calls(client, {"EditMemoryLocation"})[0][1]
    assert body["color_index"] == 3 and body["comments"] == "hi" and body["start_time"] == "4|1|000"
    assert body["general_properties"] == {"zoom_settings": False}
    assert (res.markers[0].name, res.markers[0].samples) == ("New", 288000)


def test_markers_dry_run_changes_nothing(client):
    res = timeline.manage_markers(client, "create", [MarkerSpec(name="A", position="5|1")], dry_run=True)
    assert res.actions[0].command == "CreateMemoryLocation" and calls(client) == []


# ---------------------------------------------------------------- selection + edits

def test_selection_repeat(client, world):
    res = timeline.set_selection_and_edit(client, ["Kick St"], "6|1", "7|1", edit="repeat", repeat_count=2)
    seq = [(c, b) for c, b in calls(client)]
    assert seq == [("SelectTracksByName", {"track_names": ["Kick St"], "selection_mode": "SM_Replace"}),
                   ("SetTimelineSelection", {"in_time": "480000", "out_time": "576000", "location_type": "TLType_Samples"}),
                   ("RepeatSelection", {"num_repeats": 2})]
    assert (res.start, res.end, res.start_samples) == ("6|1|000", "7|1|000", 480000)
    assert res.selection_after["start"] == "6|1|000"


def test_selection_refusals(client):
    with pytest.raises(TimelineRefused) as e:
        timeline.set_selection_and_edit(client, ["Nope"], "1|1", "2|1")
    assert e.value.code == "UNKNOWN_TRACK"
    with pytest.raises(TimelineRefused) as e:
        timeline.set_selection_and_edit(client, ["Kick St"], "2|1", "1|1")
    assert e.value.code == "BAD_RANGE"
    with pytest.raises(TimelineRefused) as e:
        timeline.set_selection_and_edit(client, ["Kick St"], "1|1", "2|1", edit="fades", fade_preset="Bogus",
                                        fade_presets=lambda: ["Only New Fades"])
    assert e.value.code == "UNKNOWN_FADE_PRESET" and "Only New Fades" in str(e.value)
    with pytest.raises(TimelineRefused):
        timeline.set_selection_and_edit(client, ["Kick St"], "1|1", "2|1", edit="repeat", repeat_count=0)
    assert calls(client) == []


def test_selection_fades_with_known_preset(client):
    timeline.set_selection_and_edit(client, ["Kick St"], "1|1", "2|1", edit="fades", fade_preset="Only New Fades",
                                    fade_presets=lambda: ["Only New Fades"])
    assert calls(client)[-1] == ("CreateFadesBasedOnPreset", {"fade_preset_name": "Only New Fades",
                                                               "auto_adjust_bounds": True})


def test_selection_mismatch_stops_before_edit(client, world):
    world.responses["SetTimelineSelection"] = lambda b: None  # selection does not move
    with pytest.raises(RuntimeError, match="SELECTION_MISMATCH"):
        timeline.set_selection_and_edit(client, ["Kick St"], "6|1", "7|1", edit="duplicate")
    assert "DuplicateSelection" not in [c for c, _ in calls(client)]


def test_fade_presets_listing(tmp_path):
    (tmp_path / "Only New Fades.fdpreset").write_text("x")
    (tmp_path / "readme.txt").write_text("x")
    assert timeline.list_fade_presets(tmp_path) == ["Only New Fades"]
    assert timeline.list_fade_presets(tmp_path / "missing") == []


# ---------------------------------------------------------------- catalog tool

def test_search_sample_catalog_tool(monkeypatch):
    row = {"id": "a", "filename": "a.wav", "abs_path": r"E:\a.wav", "tags": ["kick"], "duration_sec": 0.2,
           "sample_rate": 48000, "channels": 1, "exists": True}
    seen = {}
    monkeypatch.setattr(server.catalog, "search", lambda **kw: seen.update(kw) or [row])
    res = server.search_sample_catalog(query="kick", channels=1, limit=5)
    assert res.count == 1 and res.samples[0].id == "a"
    assert seen["query"] == "kick" and seen["limit"] == 5
