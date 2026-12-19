"""The planner, without Pro Tools."""
import json
import random
from pathlib import Path

from ptpilot.plan import build_plan, check_plan, from_raw
from ptpilot.settings import PALETTE, Store, clean, defaults

FIX = Path(__file__).parents[1] / "fixtures" / "GetTrackList.json"


def t(name, parent=None, type_="TT_Audio", **kw):
    return {"name": name, "type": type_, "format": "TF_Mono", "timebase": "TTB_Samples", "color": "#111111", "parent": parent,
            "clips": True, "automation": False, "muted": False, "soloed": False, "frozen": False, "hidden": False, "inactive": False, **kw}


def plan(tracks, overrides=None, layout=None, **settings):
    p = build_plan(tracks, {**defaults(), **settings}, overrides, layout)
    check_plan(tracks, p)
    return p


def shape(p):
    return [("  " * r.depth) + r.name for r in p.rows]


RF, BF, AUX = "TT_RoutingFolder", "TT_BasicFolder", "TT_Aux"


def test_default_order_and_folders():
    p = plan([t(n) for n in ("Perc", "Open Hat", "Snare", "Clap", "Hi Hat", "Kick", "808", "Riser", "FX", "Piano", "Gtr", "Vox 2", "Vox 1")])
    assert shape(p) == ["Vocals", "  Vox 2", "  Vox 1", "Melodies", "  Piano", "  Gtr", "808",
                        "Drums", "  Kick", "  Hi Hat", "  Clap", "  Snare", "  Open Hat", "  Perc", "SFX", "  Riser", "  FX"]
    assert {r.color for r in p.rows if r.group == "drums"} == {"#BD520E"}


def test_folders_off_and_colors_off():
    p = plan([t("Kick"), t("Vox"), t("Vox 2")], use_folders=False, use_colors=False)
    assert shape(p) == ["Vox", "Vox 2", "Kick"] and {r.color for r in p.rows} == {None}


def test_folder_name_clash():
    p = plan([t("vocals"), t("Vox"), t("Vocals Folder")])
    assert p.rows[0].name == "Vocals Folder 2"


def test_old_plain_folder_name_is_free_again():
    p = plan([t("Vocals", type_=BF), t("Vox", "Vocals"), t("Vox 2", "Vocals")])
    assert shape(p) == ["Vocals", "  Vox", "  Vox 2"] and p.removed_folders == ["Vocals"] and p.rows[0].new


def test_unknown_is_asked_then_placed():
    tracks = [t("Kick"), t("Audio 14")]
    p = plan(tracks)
    assert p.ask == ["Audio 14"] and shape(p) == ["Kick", "Audio 14"]
    p = plan(tracks, {"Audio 14": {"group": "drums", "slot": "perc"}})
    assert p.ask == [] and shape(p) == ["Drums", "  Kick", "  Audio 14"]
    p = plan(tracks, {"Audio 14": {"group": "unsorted"}})
    assert p.ask == [] and p.rows[-1].color == defaults()["other_color"]


def test_unknown_takes_its_old_folders_group():
    p = plan([t("Drum stuff", type_=BF), t("Audio 1", "Drum stuff"), t("Kick", "Drum stuff")])
    assert p.ask == [] and shape(p) == ["Drums", "  Kick", "  Audio 1"]


def test_routing_folder_is_kept_with_its_tracks():
    p = plan([t("Drum Bus", type_=RF), t("Snare", "Drum Bus"), t("Kick", "Drum Bus"), t("Vox", "Drum Bus"), t("Verb", "Drum Bus", AUX), t("Perc")])
    assert shape(p) == ["Vox", "Drums", "  Drum Bus", "    Kick", "    Snare", "    Verb", "  Perc"]


def test_mix_bus_holding_everything_goes_to_the_bottom_and_lets_go():
    p = plan([t("Mix Bus", type_=RF), t("DRM", "Mix Bus", RF), t("Kick", "DRM"), t("Snare", "DRM"), t("Vox", "Mix Bus"),
              t("Piano", "Mix Bus"), t("Click", type_=AUX)])
    assert shape(p) == ["Vox", "Piano", "DRM", "  Kick", "  Snare", "Mix Bus", "Click"]


def test_empty_routing_folder_uses_its_name():
    p = plan([t("Vox Bus", type_=RF), t("Bus 3", type_=RF), t("Vox")])
    assert shape(p) == ["Vocals", "  Vox Bus", "  Vox", "Bus 3"] or shape(p) == ["Vocals", "  Vox", "  Vox Bus", "Bus 3"]


def test_tidy_returns_folder_is_kept():
    p = plan([t("Effects Returns", type_=BF), t("xReverb", "Effects Returns", AUX), t("xDelay", "Effects Returns", AUX), t("Kick"), t("Mix", type_=AUX)])
    assert shape(p) == ["Kick", "Effects Returns", "  xReverb", "  xDelay", "Mix"]


def test_custom_group():
    s = defaults()
    s["groups"].insert(0, {"id": "g_808s", "name": "808s", "color": "#00FFAA", "folder": True, "slots": []})
    s["words"] = [{"text": "808", "group": "g_808s"}]
    s = clean(s)
    p = plan([t("Kick"), t("808 A"), t("808 B")], **s)
    assert shape(p) == ["808s", "  808 A", "  808 B", "Kick"]


def test_removed_group_means_its_tracks_are_asked():
    s = defaults()
    s["groups"] = [g for g in s["groups"] if g["id"] != "sfx"]
    assert plan([t("Riser")], **s).ask == ["Riser"]


def test_real_session_keeps_every_track():
    tracks = [from_raw(x) for x in json.loads(FIX.read_text(encoding="utf-8"))["response"]["track_list"]]
    p = plan(tracks)
    assert len(p.rows) - sum(r.new for r in p.rows) == len(tracks)


def test_random_trees_never_lose_a_track():
    rnd = random.Random(7)
    names = ["Kick", "Vox", "Gtr", "808", "Riser", "Audio", "Verb", "Bus", "Snare", "Pad"]
    for _ in range(300):
        tracks, folders = [], []
        for i in range(rnd.randint(1, 25)):
            kind = rnd.choice([BF, RF, AUX, "TT_Audio", "TT_Audio", "TT_Audio", "TT_Instrument", "TT_Vca"])
            par = rnd.choice(folders + [None]) if folders else None
            n = f"{rnd.choice(names)} {i}"
            tracks.append(t(n, par, kind))
            if kind in (BF, RF):
                folders.append(n)
        plan(tracks, use_folders=rnd.random() > .2)


def test_settings_survive_rubbish(tmp_path):
    (tmp_path / "settings.json").write_text("{nope", encoding="utf-8")
    s = Store(tmp_path)
    assert s.notice and s.data == defaults() and (tmp_path / "settings.broken.json").exists()
    assert clean({"groups": [{"id": "x"}, 3] if False else [{"id": "x"}], "use_folders": "yes", "mix_color": "blue"}) == defaults()
    assert clean({"other_color": "#abcdef"})["other_color"] == "#27C1FD"  # snapped to a Pro Tools color


def test_colors_are_pro_tools_colors():
    """Pro Tools paints only its own 69 colors, so ptPilot shows and saves only those."""
    fixture = json.loads((Path(__file__).parents[1] / "fixtures" / "GetColorPalette.json").read_text(encoding="utf-8"))
    assert PALETTE == ["#" + c[3:].upper() for c in fixture["response"]["color_list"]]
    d = defaults()
    assert {g["color"] for g in d["groups"]} | {d["other_color"], d["mix_color"]} <= set(PALETTE)
    assert clean({"groups": [{"id": "x", "name": "X", "color": "#ff0000"}]})["groups"][0]["color"] == "#BC000D"


def test_installer_choices_go_into_settings_once(tmp_path):
    (tmp_path / "install.json").write_text('{"open_with_pro_tools": true}', encoding="utf-8")
    assert Store(tmp_path).data["open_with_pro_tools"] is True
    assert not (tmp_path / "install.json").exists() and Store(tmp_path).data["open_with_pro_tools"] is True


def test_remember_and_history(tmp_path):
    s = Store(tmp_path)
    s.remember("Blorp_2", "drums", "kick")
    assert Store(tmp_path).data["words"] == [{"text": "blorp 2", "group": "drums", "slot": "kick"}]
    s.add_history("a", "b", "now")
    assert s.history()[0]["original"] == "a"
    s.reset()
    assert s.data["words"] == []


def test_mix_bus_is_a_mix_folder_even_when_one_group_fills_it():
    p = plan([t("Mix Bus", type_=RF), t("sFX", "Mix Bus", RF), t("Riser", "sFX"), t("Vox", "Mix Bus")])
    assert shape(p) == ["Vox", "sFX", "  Riser", "Mix Bus"]


def test_layout_for_one_song():
    tracks = [t("Kick"), t("Snare"), t("Vox"), t("Vox 2"), t("Piano"), t("Gtr")]
    p = plan(tracks, layout={"groups": ["melodies", "vocals"], "colors": {"melodies": "#123abc", "nope": "red"},
                             "order": ["Gtr", "Piano", "Vox 2", "Vox", "Snare", "Kick"]})
    assert shape(p) == ["Melodies", "  Gtr", "  Piano", "Vocals", "  Vox 2", "  Vox", "Drums", "  Snare", "  Kick"]
    assert {r.color for r in p.rows if r.group == "melodies"} == {"#123ABC"}
    assert plan(tracks).rows[0].name == "Vocals"  # the house rules are untouched


def test_deleted_tracks_leave_the_plan():
    tracks = [t("Kick"), t("Audio 14"), t("Junk", type_=BF), t("Verb", "Junk", AUX), t("Audio 3", "Junk")]
    p = plan(tracks, {"Audio 14": {"group": "delete"}, "Audio 3": {"group": "delete"}})
    assert p.deleted == ["Audio 14", "Audio 3"] and p.ask == []
    assert shape(p) == ["Kick", "Junk", "  Verb"] and "delete" not in p.counts


def test_master_then_print_at_the_bottom_outside_folders():
    tracks = [t("Print", "Mix stuff"), t("Mix stuff", type_=BF), t("Verb", "Mix stuff", AUX), t("Master 1", type_="TT_Master"),
              t("Mix Bus", type_=AUX), t("Vox"), t("Vox Print"), t("Click", type_=AUX)]
    p = plan(tracks)
    assert shape(p) == ["Vocals", "  Vox", "  Vox Print", "Mix stuff", "  Verb", "Click", "Mix Bus", "Master 1", "Print"]  # signal flow
    assert {r.color for r in p.rows if r.group == "mix"} == {defaults()["mix_color"]}
    p = plan(tracks, layout={"order": ["Print", "Master 1"]})  # the user's order wins
    assert [r.name for r in p.rows if r.group == "mix"][:2] == ["Print", "Master 1"]
