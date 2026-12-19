"""Live smoke test against the running Pro Tools (test mode always).

    uv run python scripts/smoke_live.py --phase 1

Phase 1: read-only overview of whatever session is open.
Phase 2: session create/template/save/close/open in the sandbox; ends with ptmcp_sandbox open.
         Refuses to start if a non-sandbox session is open.
Phase 3: track layout + update + delete (token) in a throwaway sandbox session; ends with
         ptmcp_sandbox open. Refuses to start if a non-sandbox session is open.
Phase 4: markers, selection edits, sample spotting (incl. a 44.1k file and mono-on-stereo) in a
         throwaway sandbox session; ends with ptmcp_sandbox open. Refuses a non-sandbox session.
Phase 5: dry runs and undo/redo (markers, a spotted clip) in a throwaway sandbox session; ends with
         ptmcp_sandbox open. Refuses a non-sandbox session.
Prints JSON; exit 1 on failure.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

os.environ.pop("PTMCP_MODE", None)  # smoke runs are always test mode

from protools_mcp import audit, catalog, orchestrator, timeline  # noqa: E402
from protools_mcp.schemas import MarkerSpec, Placement, TrackGroup  # noqa: E402
from protools_mcp.ptsl_client import ProToolsClient  # noqa: E402


def phase1(client: ProToolsClient) -> dict:
    before = len(client.track_list())
    overview = orchestrator.session_overview(client)
    after = len(client.track_list())
    out = overview.model_dump()
    problems = []
    if overview.mode != "test":
        problems.append(f"mode is {overview.mode}, expected test")
    if not overview.ptsl_version:
        problems.append("no PTSL version")
    if overview.session is not None:
        s = overview.session
        if s.sample_rate is None:
            problems.append("sample rate not recognized")
        if s.bit_depth is None:
            problems.append("bit depth not recognized")
        if not s.counter_format:
            problems.append("counter format missing")
    if before != after or after != overview.track_count:
        problems.append(f"track count changed: {before} -> {overview.track_count} -> {after}")
    out["smoke"] = {"phase": 1, "track_count_before": before, "track_count_after": after,
                    "ok": not problems, "problems": problems}
    return out


def phase2(client: ProToolsClient) -> dict:
    sandbox = Path(client.settings.sandbox_root)
    tmp = sandbox / f"tmp_{datetime.now():%Y%m%d_%H%M%S}"
    canonical = sandbox / "ptmcp_sandbox" / "ptmcp_sandbox.ptx"
    steps: list[str] = []
    problems: list[str] = []

    def check(label: str, ok: bool) -> None:
        (steps if ok else problems).append(label)

    def refuses(code: str, fn) -> bool:
        try:
            fn()
        except orchestrator.SessionRefused as exc:
            return exc.code == code
        return False

    open_now = client.session_path()
    if open_now and not client.in_sandbox(open_now):
        raise RuntimeError(f"NON_SANDBOX_SESSION_OPEN: '{open_now}'. Ask the user to save and close it.")
    if open_now:
        orchestrator.manage_session(client, action="close", close_current="save")

    made = orchestrator.create_session(client, name="smoke_blank", location=str(tmp))
    check("create 48k/24", made.session.sample_rate == 48000 and made.session.bit_depth == "24-bit")

    orchestrator.create_session(
        client, name="smoke_beats", location=str(tmp), close_current="save",
        template=str(orchestrator.TEMPLATES_ROOT / "Getting Started" / "Beats.ptxt"))
    check("create from Beats template", len(client.track_list()) > 0)

    orchestrator.manage_session(client, action="save")
    orchestrator.manage_session(client, action="close", close_current="save")
    check("save + close", client.session_path() is None)
    # Reopen the blank session, not the Beats one: opening a Beats-based session on this machine
    # shows a "missing plugins" dialog that blocks PTSL until someone clicks it.
    orchestrator.manage_session(client, action="open", path=made.session.path)
    check("reopen", client.session_info()["name"] == "smoke_blank")
    blank_tracks = [t["name"] for t in client.track_list()]

    check("overwrite refused", refuses("ALREADY_EXISTS", lambda: orchestrator.create_session(
        client, name="smoke_blank", location=str(tmp), close_current="save")))
    check("outside sandbox refused", refuses("SANDBOX_VIOLATION", lambda: orchestrator.create_session(
        client, name="smoke_out", location=client.settings.sessions_root, close_current="save")))
    check("refuse by default", refuses("SESSION_ALREADY_OPEN", lambda: orchestrator.create_session(
        client, name="smoke_x", location=str(tmp))))

    if canonical.exists():
        orchestrator.manage_session(client, action="open", path=str(canonical), close_current="save")
    else:
        orchestrator.create_session(client, name="ptmcp_sandbox", location=str(sandbox),
                                    close_current="save")
    info = client.session_info()
    check("canonical sandbox open (48k/24)",
          info is not None and info["name"] == "ptmcp_sandbox" and info["sample_rate"] == 48000
          and info["bit_depth"] == "24-bit")
    return {"session": info, "throwaway_dir": str(tmp), "blank_session_tracks": blank_tracks,
            "smoke": {"phase": 2, "ok": not problems, "passed": steps, "problems": problems}}


def phase3(client: ProToolsClient) -> dict:
    from protools_mcp.schemas import TrackGroup

    sandbox = Path(client.settings.sandbox_root)
    tmp = sandbox / f"tmp_{datetime.now():%Y%m%d_%H%M%S}"
    canonical = sandbox / "ptmcp_sandbox" / "ptmcp_sandbox.ptx"
    steps: list[str] = []
    problems: list[str] = []

    def check(label: str, ok: bool) -> None:
        (steps if ok else problems).append(label)

    def refused(code: str, fn) -> bool:
        try:
            fn()
        except orchestrator.SessionRefused as exc:
            return exc.code == code
        return False

    open_now = client.session_path()
    if open_now and not client.in_sandbox(open_now):
        raise RuntimeError(f"NON_SANDBOX_SESSION_OPEN: '{open_now}'. Ask the user to save and close it.")
    orchestrator.create_session(client, name="smoke_layout", location=str(tmp),
                                close_current="save" if open_now else "refuse")
    base = {t["name"] for t in client.track_list()}

    groups = [
        TrackGroup(name="Audio", count=10, type="audio", format="stereo", color="blue"),
        TrackGroup(name="Lead_Vox", type="audio", format="mono", color="red"),
        TrackGroup(name="Drum Bus", type="routing_folder", format="stereo", color="orange"),
        TrackGroup(name="Kick", type="audio", format="mono", folder="Drum Bus", color="orange"),
        TrackGroup(name="Snare", type="audio", format="mono", folder="Drum Bus", color="orange"),
    ]
    dry = orchestrator.build_track_layout(client, groups, dry_run=True)
    check("dry run changes nothing", {t["name"] for t in client.track_list()} == base)
    built = orchestrator.build_track_layout(client, groups)
    check("dry run == executed plan", dry.actions == built.actions)
    tracks = {t["name"]: t for t in client.track_list()}
    want = [f"Audio {i:02d}" for i in range(1, 11)] + ["Lead_Vox", "Drum Bus", "Kick", "Snare"]
    check("all 14 names exist", all(n in tracks for n in want) and built.created == want)
    check("no temp names left", not any(n.startswith(orchestrator.TEMP_PREFIX) for n in tracks))
    check("audio stereo x10", all(tracks[f"Audio {i:02d}"]["format"] == "stereo" for i in range(1, 11)))
    check("Lead_Vox mono", tracks["Lead_Vox"]["format"] == "mono")
    check("Drum Bus is a routing folder", tracks["Drum Bus"]["type"] == "routing_folder")
    check("Kick/Snare inside Drum Bus",
          tracks["Kick"]["parent_folder"] == "Drum Bus" and tracks["Snare"]["parent_folder"] == "Drum Bus")
    palette = client.color_palette()
    for a in built.actions:
        if a.step == "color":
            exp = "#FF" + palette[a.body["color_index"] - 1][1:]
            check(f"color {a.body['track_names'][0]}",
                  all(tracks[n]["color"].upper() == exp for n in a.body["track_names"]))
    check("routing warning present", any("main output" in w for w in built.warnings))

    count = len(tracks)
    check("collision refused", refused("NAME_COLLISION", lambda: orchestrator.build_track_layout(
        client, [TrackGroup(name="Lead_Vox", type="audio", format="mono")])))
    check("collision created nothing", len(client.track_list()) == count)
    sfx = orchestrator.build_track_layout(client, [TrackGroup(name="Lead_Vox", type="audio", format="mono")],
                                          on_conflict="suffix")
    check("suffix retry made Lead_Vox_2", sfx.created == ["Lead_Vox_2"]
          and "Lead_Vox_2" in {t["name"] for t in client.track_list()})

    orchestrator.update_tracks(client, ["Audio 01", "Audio 02"], mute=True)
    orchestrator.update_tracks(client, ["Audio 03"], solo=True)
    orchestrator.update_tracks(client, ["Audio 10"], hidden=True)
    res = orchestrator.update_tracks(client, ["Kick"], record_arm=True, inactive=False)
    st = {t["name"]: t for t in client.track_list()}
    check("mute/solo/hide/arm applied", st["Audio 01"]["muted"] and st["Audio 02"]["muted"]
          and st["Audio 03"]["soloed"] and st["Audio 10"]["hidden"] and st["Kick"]["record_armed"]
          and res.tracks[0].record_armed)
    orchestrator.update_tracks(client, ["Audio 03"], solo=False)
    orchestrator.update_tracks(client, ["Kick"], record_arm=False)
    check("unknown name refused", refused("UNKNOWN_TRACKS", lambda: orchestrator.update_tracks(
        client, ["Audio 01", "Nope"], mute=False)))

    victims = want + ["Lead_Vox_2"]
    step1 = orchestrator.update_tracks(client, victims, delete=True)
    check("delete step 1 changes nothing", len(client.track_list()) == count + 1 and step1.confirm_token)
    check("delete without matching token refused", refused("CONFIRM_TOKEN_REQUIRED", lambda: orchestrator.update_tracks(
        client, victims[:-1], delete=True, confirm_token=step1.confirm_token)))
    step1 = orchestrator.update_tracks(client, victims, delete=True)
    gone = orchestrator.update_tracks(client, victims, delete=True, confirm_token=step1.confirm_token)
    left = {t["name"] for t in client.track_list()}
    check("delete with token removed all test tracks", left == base and len(gone.deleted) == len(victims))
    check("token is single-use", refused("CONFIRM_TOKEN_REQUIRED", lambda: orchestrator.update_tracks(
        client, ["Click 1"] if "Click 1" in left else victims, delete=True, confirm_token=step1.confirm_token)))

    orchestrator.manage_session(client, action="open", path=str(canonical), close_current="save")
    info = client.session_info()
    check("canonical sandbox reopened", info is not None and info["name"] == "ptmcp_sandbox")
    return {"session": info, "throwaway_dir": str(tmp), "created": built.created,
            "warnings": built.warnings, "delete_plan": step1.plan,
            "smoke": {"phase": 3, "ok": not problems, "passed": steps, "problems": problems}}


def _pick(**kw) -> dict:
    rows = [r for r in catalog.search(limit=20, **kw) if r["exists"]]
    if not rows:
        raise RuntimeError(f"No catalog sample for {kw}")
    return rows[0]


def phase4(client: ProToolsClient) -> dict:
    sandbox = Path(client.settings.sandbox_root)
    tmp = sandbox / f"tmp_{datetime.now():%Y%m%d_%H%M%S}"
    canonical = sandbox / "ptmcp_sandbox" / "ptmcp_sandbox.ptx"
    steps: list[str] = []
    problems: list[str] = []

    def check(label: str, ok: bool) -> None:
        (steps if ok else problems).append(label)

    def refused(code: str, fn) -> bool:
        try:
            fn()
        except orchestrator.SessionRefused as exc:
            return exc.code == code
        return False

    open_now = client.session_path()
    if open_now and not client.in_sandbox(open_now):
        raise RuntimeError(f"NON_SANDBOX_SESSION_OPEN: '{open_now}'. Ask the user to save and close it.")
    orchestrator.create_session(client, name="smoke_timeline", location=str(tmp),
                                close_current="save" if open_now else "refuse")
    orchestrator.build_track_layout(client, [TrackGroup(name="Drums St", type="audio", format="stereo"),
                                             TrackGroup(name="Perc M", type="audio", format="mono")])

    # markers
    mk = timeline.manage_markers(client, "create", [MarkerSpec(name="Intro", position="1|1|000"),
                                                    MarkerSpec(name="Hook", position="9|1|000")])
    hook_samples = int(client.time_as("9|1|000", "TLType_BarsBeats", "TLType_Samples"))
    listed = {m.name: m for m in timeline.manage_markers(client, "list").markers}
    check("markers Intro 1|1|000 and Hook 9|1|000",
          listed.get("Intro") and listed["Intro"].position == "1|1|000" and listed["Intro"].samples == 0
          and listed.get("Hook") and listed["Hook"].position == "9|1|000" and listed["Hook"].samples == hook_samples)
    timeline.manage_markers(client, "edit", [MarkerSpec(name="Hook", comments="chorus")])
    check("marker edit keeps position", {m.name: m for m in timeline.manage_markers(client, "list").markers}
          ["Hook"].samples == hook_samples)
    check("duplicate marker refused", refused("MARKER_REFUSED", lambda: timeline.manage_markers(
        client, "create", [MarkerSpec(name="Intro", position="2|1")])))

    # spotting
    kick48 = _pick(query="kick", sample_rate=48000, channels=2, max_dur=1.5)
    kick44 = _pick(query="kick", sample_rate=44100, channels=1, max_dur=1.5)
    snr44 = _pick(query="snare", sample_rate=44100, channels=2, max_dur=1.5)
    hits = [Placement(sample_id=kick48["id"], track="Drums St", position="1|1|000"),
            Placement(sample_id=kick48["id"], track="Drums St", position="2|1|000"),
            Placement(sample_id=snr44["id"], track="Drums St", position="1|3|000"),
            Placement(sample_id=kick44["id"], track="Perc M", position="1|2|480"),
            Placement(sample_id=kick44["id"], track="Drums St", position="3|1|000")]
    clips_before = len(client.clip_list())
    dry = timeline.spot_audio_hits(client, hits, dry_run=True)
    check("spot dry run changes nothing", len(client.clip_list()) == clips_before)
    check("dry run plans convert for 44.1k", {i.sample_id: i.operation for i in dry.imports}
          == {kick48["id"]: "copy", snr44["id"]: "convert", kick44["id"]: "convert"})
    check("unknown id refused", refused("UNKNOWN_SAMPLE", lambda: timeline.spot_audio_hits(
        client, [Placement(sample_id="no_such_sample", track="Drums St", position="1|1")])))
    t0 = time.perf_counter()
    spot = timeline.spot_audio_hits(client, hits)
    spot_s = time.perf_counter() - t0
    check("all hits landed at exact samples on the right track", spot.ok)
    check("hit samples match dry run", [h.samples for h in spot.hits] == [h.samples for h in dry.hits])
    check("no blocking dialog (spot batch < 20 s)", spot_s < 20)
    rates = {}
    files = {c["file_id"] for c in client.clip_list()}
    for fid in files:
        info = (client._raw("GetMediaFileInfo", {"file_id": fid}) or {}).get("audio_file_info") or {}
        rates[info.get("file_path", fid)] = info.get("sample_rate")
    check("imported files are all 48k", rates and all(r == "SR_48000" for r in rates.values()))

    # selection edits on bars 5-6 (empty) after spotting a hit there
    timeline.spot_audio_hits(client, [Placement(sample_id=kick48["id"], track="Drums St", position="5|1|000")])
    dup = timeline.set_selection_and_edit(client, ["Drums St"], "5|1|000", "6|1|000", edit="duplicate")
    check("duplicate moves selection to 6|1-7|1",
          (dup.selection_after["start"], dup.selection_after["end"]) == ("6|1|000", "7|1|000"))
    rep = timeline.set_selection_and_edit(client, ["Drums St"], "5|1|000", "6|1|000", edit="repeat", repeat_count=2)
    check("repeat x2 covers 6|1-8|1",
          (rep.selection_after["start"], rep.selection_after["end"]) == ("6|1|000", "8|1|000"))
    con = timeline.set_selection_and_edit(client, ["Drums St"], "5|1|000", "6|1|000", edit="consolidate")
    check("consolidate keeps selection", con.selection_after["start"] == "5|1|000")
    presets = timeline.list_fade_presets()
    if "Only New Fades" in presets:
        timeline.set_selection_and_edit(client, ["Drums St"], "1|1|000", "3|1|000", edit="fades",
                                        fade_preset="Only New Fades")
        steps.append("fades preset ran")
    check("unknown fade preset refused", refused("UNKNOWN_FADE_PRESET", lambda: timeline.set_selection_and_edit(
        client, ["Drums St"], "1|1", "2|1", edit="fades", fade_preset="No Such Preset")))

    orchestrator.manage_session(client, action="open", path=str(canonical), close_current="save")
    info = client.session_info()
    check("canonical sandbox reopened", info is not None and info["name"] == "ptmcp_sandbox")
    return {"session": info, "throwaway_dir": str(tmp), "markers": [m.model_dump() for m in mk.markers],
            "imports": [i.model_dump() for i in spot.imports], "hits": [h.model_dump() for h in spot.hits],
            "spot_seconds": round(spot_s, 2), "file_rates": rates, "fade_presets": presets,
            "smoke": {"phase": 4, "ok": not problems, "passed": steps, "problems": problems}}


def phase5(client: ProToolsClient) -> dict:
    sandbox = Path(client.settings.sandbox_root)
    tmp = sandbox / f"tmp_{datetime.now():%Y%m%d_%H%M%S}"
    canonical = sandbox / "ptmcp_sandbox" / "ptmcp_sandbox.ptx"
    steps: list[str] = []
    problems: list[str] = []

    def check(label: str, ok: bool) -> None:
        (steps if ok else problems).append(label)

    def has_clips(name: str) -> bool:
        raw = client._raw("GetTrackList")["track_list"]
        return next(t for t in raw if t["name"] == name)["track_attributes"]["contains_clips"]

    def markers() -> list[str]:
        return [m["name"] for m in client.memory_locations()]

    open_now = client.session_path()
    if open_now and not client.in_sandbox(open_now):
        raise RuntimeError(f"NON_SANDBOX_SESSION_OPEN: '{open_now}'. Ask the user to save and close it.")
    orchestrator.create_session(client, name="smoke_history", location=str(tmp),
                                close_current="save" if open_now else "refuse")
    orchestrator.build_track_layout(client, [TrackGroup(name="Hits", type="audio", format="stereo")])
    kick = _pick(query="kick", sample_rate=48000, channels=2, max_dur=1.5)
    hit = [Placement(sample_id=kick["id"], track="Hits", position="1|1|000")]

    orchestrator.update_tracks(client, ["Hits"], mute=True, dry_run=True)
    gone = orchestrator.update_tracks(client, ["Hits"], delete=True, dry_run=True)
    timeline.spot_audio_hits(client, hit, dry_run=True)
    st = {t["name"]: t for t in client.track_list()}
    check("dry runs change nothing", "Hits" in st and not st["Hits"]["muted"] and not has_clips("Hits")
          and gone.confirm_token is None)

    timeline.manage_markers(client, "create", [MarkerSpec(name="Intro", position="1|1|000")])
    check("clip spotted", timeline.spot_audio_hits(client, hit).ok and has_clips("Hits"))
    undone = orchestrator.session_history(client, "undo")
    check("undo removes the spotted clip", undone.steps_done == 1 and not has_clips("Hits"))
    redone = orchestrator.session_history(client, "redo")
    check("redo restores it", redone.steps_done == 1 and has_clips("Hits"))
    back = orchestrator.session_history(client, "undo", 3)
    check("undo 3 removes clip and marker", back.steps_done == 3 and not has_clips("Hits") and not markers())
    again = orchestrator.session_history(client, "redo", 3)
    check("redo 3 restores clip and marker", again.steps_done == 3 and has_clips("Hits") and markers() == ["Intro"])
    over = orchestrator.session_history(client, "redo")
    check("nothing to redo is reported", over.steps_done == 0 and over.warnings)

    orchestrator.manage_session(client, action="open", path=str(canonical), close_current="discard")
    info = client.session_info()
    check("canonical sandbox reopened", info is not None and info["name"] == "ptmcp_sandbox")
    return {"session": info, "throwaway_dir": str(tmp), "undone": back.operations,
            "smoke": {"phase": 5, "ok": not problems, "passed": steps, "problems": problems}}


PHASES = {1: phase1, 2: phase2, 3: phase3, 4: phase4, 5: phase5}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", type=int, required=True, choices=sorted(PHASES))
    args = ap.parse_args()
    client = ProToolsClient(mode="test")
    try:
        with audit.tool_call(f"script:smoke_live:p{args.phase}", "test", {"phase": args.phase}):
            out = PHASES[args.phase](client)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, indent=2))
        return 1
    finally:
        client.close()
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if out["smoke"]["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
