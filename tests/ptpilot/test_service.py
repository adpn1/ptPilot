"""The helper: guard, text parsing, stems naming, demo service, and the line protocol."""
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from conftest import FakeEngine, session_responses, track
from ptpilot import audio, esi, sorter, stems
from ptpilot.client import NotAllowed, PilotClient
from ptpilot.demo import DemoService
from ptpilot.settings import Store


def client(path=r"C:\Music\song\song.ptx", sandbox=None, **more):
    engine = FakeEngine({**session_responses(path, [track("Kick", 1)]), **more})
    return PilotClient(engine_factory=lambda **_: engine, sandbox=sandbox), engine


# ---- guard

def test_the_users_song_cannot_be_changed(monkeypatch):
    monkeypatch.delenv("PILOT_SANDBOX", raising=False)
    c, e = client()
    for command in ("DeleteTracks", "SaveSession", "CloseSession", "Import", "CreateNewTracks"):
        with pytest.raises(NotAllowed):
            c.run(command, {})
    with pytest.raises(NotAllowed):
        c.open_session(r"C:\Music\other.ptx")
    assert all(n.startswith("Get") for n, _ in e.calls)


def test_a_permit_works_once():
    c, e = client()
    c.permit("SaveSession", r"C:\Music\song\song.ptx")
    c.save_session()
    with pytest.raises(NotAllowed):
        c.save_session()
    assert [n for n, _ in e.calls].count("SaveSession") == 1


def test_own_sessions_can_be_changed_but_never_claimed_over_a_file(tmp_path):
    ptx = tmp_path / "song (ptPilot).ptx"
    c, _ = client(str(ptx))
    c.own(ptx)
    c.run("DeleteTracks", {"track_names": ["Kick"]})
    (tmp_path / "real.ptx").write_text("x")
    with pytest.raises(NotAllowed):
        c.own(tmp_path / "real.ptx")


def test_sandbox_refuses_everything_outside(tmp_path):
    c, _ = client(sandbox=str(tmp_path))
    c.permit("SaveSession", r"C:\Music\song\song.ptx")
    with pytest.raises(NotAllowed):
        c.save_session()


# ---- text export

TEXT = """SESSION NAME:\tx\nSESSION START TIMECODE:\t00:57:00:00\n\nP L U G - I N S  L I S T I N G\nMANUFACTURER\tPLUG-IN NAME\tVERSION\tFORMAT\tSTEMS\tNUMBER OF INSTANCES
Avid   \tEQ3 7-Band\t26.4\tAAX Native\tMono / Mono\t2 active\n       \tLo-Fi\t26.4\tAAX Native\tMono / Mono\t1 active\n\nT R A C K  L I S T I N G
TRACK NAME:\t 808 Bass (Stereo)\nCOMMENTS:\t\nUSER DELAY:\t0 Samples\nSTATE: \nPLUG-INS: \nCHANNEL \tEVENT\tCLIP NAME\tSTART TIME\tEND TIME\tDURATION\tSTATE
1\t1\t808-07.L   \t  100\t  200\t 100\tUnmuted\n2\t1\t808-07.R   \t  100\t  200\t 100\tUnmuted\n\nM A R K E R S  L I S T I N G\n#\tLOCATION\n"""


def test_esi():
    assert esi.start_time(TEXT) == "00:57:00:00"
    got = esi.clips(TEXT)["808 Bass"]
    assert [(c.channel, c.base, c.start, c.end) for c in got] == [(1, "808.L", 100, 200), (2, "808.R", 100, 200)]
    assert sum(esi.instances(TEXT)) == 3
    assert esi.clips(TEXT.replace("808-07", "808-12"))["808 Bass"][0].base == "808.L"


def test_notes():
    two = TEXT.replace("COMMENTS:\t", "COMMENTS:\tmain one\nkeep it", 1)
    assert esi.notes(two) == {"808 Bass (Stereo)": ("main one\nkeep it", "0 Samples")}
    assert esi.notes(TEXT) != esi.notes(two)


@pytest.mark.parametrize("names,bpm", [(["Kick_140bpm", "Vox_140bpm", "Pad"], 140), (["Night Drive 92 BPM", "Kick"], 92), (["Kick", "808"], None),
                                       (["a 90bpm", "b 120bpm"], None), (["take 2140bpm"], None)])
def test_bpm(names, bpm):
    assert stems.bpm_of(names) == bpm


def test_copy_names(tmp_path):
    assert sorter.copy_path(tmp_path / "Song.ptx").name == "Song (ptPilot).ptx"
    (tmp_path / "Song (ptPilot).ptx").write_text("")
    assert sorter.copy_path(tmp_path / "Song.ptx").name == "Song (ptPilot 2).ptx"
    assert sorter.copy_path(tmp_path / "Song (ptPilot).ptx").name == "Song (ptPilot 2).ptx"


# ---- stems

@pytest.mark.parametrize("files,names", [
    (["MySong_Kick_140bpm", "MySong_Vox_140bpm", "MySong_808_140bpm"], ["Kick", "Vox", "808"]),
    (["01 - Kick", "02 - Snare", "03 - 808"], ["Kick", "Snare", "808"]),
    (["Vox_1", "Vox_2", "Vox_3"], ["Vox 1", "Vox 2", "Vox 3"]),
    (["a/Kick", "b/Kick"], ["a/Kick", "b/Kick"]),
    (["Kick", "kick"], ["Kick", "kick 2"]),
])
def test_tidy_names(files, names):
    assert stems.track_names(files) == names


def tone(path, freq=220, secs=1.0, rate=44100, ch=1, amp=.5):
    x = amp * np.sin(2 * np.pi * freq * np.arange(int(rate * secs)) / rate)
    sf.write(str(path), np.column_stack([x] * ch), rate)


def test_scan(tmp_path):
    tone(tmp_path / "Kick.wav")
    tone(tmp_path / "Vox.wav", ch=2)
    tone(tmp_path / "Six.wav", ch=6)
    (tmp_path / "broken.wav").write_bytes(b"nope")
    (tmp_path / "beat.mp3").write_bytes(b"x")
    s = stems.scan([str(tmp_path)])
    assert [(f["name"], f["channels"]) for f in s["files"]] == [("Kick", 1), ("Vox", 2)] and len(s["skipped"]) == 3


# ---- sound

def test_preview_skips_silence(tmp_path):
    x = np.concatenate([np.zeros(44100), .5 * np.sin(2 * np.pi * 440 * np.arange(44100) / 44100)])
    sf.write(str(tmp_path / "a.wav"), x, 44100)
    p = audio.preview([(tmp_path / "a.wav", 0, None)])
    assert .9 < p["seconds"] < 1.1 and len(p["peaks"]) == 96
    sf.write(str(tmp_path / "b.wav"), np.zeros(44100), 44100)
    assert audio.preview([(tmp_path / "b.wav", 0, None)]) is None


def test_compare(tmp_path):
    for n, amp in (("a", .5), ("b", .5), ("quiet", .2), ("silent", 0), ("tiny", .5 * 10 ** (-.1 / 20)), ("small", .5 * 10 ** (-.3 / 20))):
        tone(tmp_path / f"{n}.wav", amp=amp, secs=3, ch=2)
    f = lambda a, b, c: audio.compare(*(tmp_path / f"{n}.wav" for n in (a, b, c)))["verdict"]  # noqa: E731
    assert f("a", "a", "b") == "identical" and f("a", "a", "quiet") == "different" and f("silent", "silent", "a") == "silent"
    assert f("a", "a", "tiny") == "same" and f("a", "a", "small") == "different"  # 0.1 dB passes, 0.3 dB warns
    rnd = np.random.default_rng(1)
    for n in "xyz":
        sf.write(str(tmp_path / f"{n}.wav"), rnd.standard_normal((144000, 2)) * .1, 48000)
    assert f("x", "y", "z") == "same"


# ---- demo and protocol

def test_demo_flow(tmp_path, monkeypatch):
    monkeypatch.setattr("ptpilot.demo.time.sleep", lambda s: None)
    events = []
    s = DemoService(events.append, Store(tmp_path))
    ask = lambda do, **kw: s.handle({"id": 1, "do": do, "with": kw})  # noqa: E731
    p = ask("read")["result"]
    assert p["plan"]["ask"] == ["Audio 14", "New Track 12"] or len(p["plan"]["ask"]) == 3
    assert ask("snippet", track="Audio 14")["result"]["guess"]["group"] == "bass"
    assert ask("preview", layout={"groups": ["drums"]})["result"]["plan"]["rows"][0]["group"] == "drums"
    r = ask("sort", path=p["path"], overrides={"Audio 14": {"group": "bass", "slot": "bass"}, "Audio 7_02": {"group": "delete"}})["result"]
    assert r["problems"] == [] and events[-1]["part"] == 1 and r["tracks"] == len(p["before"]) - 1
    assert "undo" in ask("status")["result"]
    assert "redo" in ask("switch", to=r["original"])["result"]
    assert ask("nope")["ok"] is False


def test_line_protocol(tmp_path):
    env = {**os.environ, "PILOT_DATA": str(tmp_path), "PYTHONPATH": str(Path(__file__).parents[2] / "src")}
    msgs = b'garbage\n{"id": 7, "do": "get_settings"}\n{"id": 8, "do": "remember", "with": {"name": "Blorp 3", "group": "drums", "slot": "kick"}}\n'
    p = subprocess.Popen([sys.executable, "-m", "ptpilot.service", "--demo"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
    p.stdin.write(msgs)
    p.stdin.flush()
    got = [json.loads(p.stdout.readline()) for _ in range(3)]
    p.stdin.close()
    assert p.wait(10) == 0
    assert got[0] == {"event": "ready"} and got[1]["id"] == 7 and got[2]["result"]["words"][0]["text"] == "blorp"


@pytest.mark.parametrize("old,new", [(48000, 44100), (44100, 48000), (96000, 44100)])
def test_resample(tmp_path, old, new):
    tone(tmp_path / "a.wav", freq=1000, secs=1.3, rate=old, ch=2)
    audio.resample(tmp_path / "a.wav", tmp_path / "b.wav", new)
    x, rate = sf.read(str(tmp_path / "b.wav"))
    want = .5 * np.sin(2 * np.pi * 1000 * np.arange(len(x)) / new)
    assert rate == new and len(x) == round(1.3 * new)
    mid = slice(new // 10, -new // 10)
    assert np.abs(x[mid, 0] - want[mid]).max() < 1e-3


def test_mac_dialogs_are_read_from_system_events(monkeypatch):
    from ptpilot import dialogs
    monkeypatch.setattr(dialogs, "_osascript", lambda script, *a: "2\tMissing AAX Plugins\n3\t\nx\tjunk\n")
    assert dialogs._mac_dialogs() == [(2, "Missing AAX Plugins")]
    calls = []
    monkeypatch.setattr(dialogs, "_osascript", lambda script, *a: calls.append(a) or "")
    monkeypatch.setattr(dialogs.sys, "platform", "darwin")
    dialogs.press_ok(2)
    assert calls == [("2",)]
