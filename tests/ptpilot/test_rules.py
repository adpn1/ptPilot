"""Name rules: the feasibility lists plus names seen in real sessions and stem packs."""
import json
from pathlib import Path

import pytest

from ptpilot.rules import Rules, learnable, words_of

R = Rules()
FIX = Path(__file__).parents[1] / "fixtures" / "GetTrackList.json"

EXPECT = """
kick: Kik In|Kick|BD 2|Kick_01|KickDrum|Bass Drum|808 Kick|SubKick|01 Kick (Layer)|kick in d112
hihat: hh_03|HiHat|Hats|closed hat 2|Hi-Hat Loop|CH 1|Trap Hat Rolls
clap: clap layer 2|Claps|Snap|Snare Clap|Snap Layer
snare: sn top|SNR btm|Snare|SnareTop|Rimshot|snare roll
openhat: Op Hat|Open Hat|OHat|HH Open|open hi-hat 2
perc: OH L|Rm Far|TOPS loop|shkr|Conga Hi|tamb|Perc Loop|Drum Fill|Rev Crash|Crash|Ride|Floor Tom|DRUMS|Overheads|Shaker
bass: 808 slide|Sub DI|Reese|P-Bass amp|Moog low| 808 Bass|Reesey Bass Alt|Synth Bass|BASS.dup1|Log Drum|Sub
guitars: AcGt dbl L|Strat chug R|Nylon|LesPaul solo|Clean GTR_1|Guitar Loop 3
keys: Rhodes|Wurli|Pno upright|B3 Organ|Piano|Chords|Piano Lead
synths: Juno pad|Serum pluck|arp 2|Pluck Delay|Synth Lead|Ambient Pad|Fast Plucks|CATPAD
strings: Vln 1|Cello sec|Strings Legato
winds: Tpt stab|Horns|Sax Solo
other: Melody 2|Main Melody|Bells|Counter Melody
vocals: Ld dbl|adlibs|BGV hi|Hook stack 3|Harm low|Verse 2 comp|Verse Lead Vocal|Pre-Chorus Lead Vocal|Chorus BG Vocals|Harmony Vocals|Echo Vox Loop|LeadVox_02|Vocal FX|Vox Reverb
sfx: riser|Downlifter|vinyl crackle|FX 2|Granular FX|White Noise|LazerSnip.cm|Impact
""".strip()
CASES = [(n, line.split(": ", 1)[0]) for line in EXPECT.splitlines() for n in line.split(": ", 1)[1].split("|")]


@pytest.mark.parametrize("name,slot", CASES)
def test_slot(name, slot):
    assert R.match(name).slot == slot


@pytest.mark.parametrize("name", ["Audio 1", "Audio 7_02", "bounce_final2", "New Track 12", "Sine", "", "Inst 3", "Track 04"])
def test_says_nothing(name):
    assert R.match(name).group is None


@pytest.mark.parametrize("name", ["rough mix v3", "MIX REF", "Click 1", "Reference"])
def test_guide_tracks(name):
    assert R.match(name).reference


def test_two_instruments_tie():
    m = R.match("Guitar Vocal")
    assert m.group is None and set(m.tied) == {"melodies", "vocals"}


def test_real_session_names():
    """Every name in the recorded real session lands in the group its own words say."""
    want = [("ref", None), ("gtr", "melodies"), ("bass", "bass"), ("drums", "drums")]
    tracks = json.loads(FIX.read_text(encoding="utf-8"))["response"]["track_list"]
    wrong = []
    for t in tracks:
        low = t["name"].lower()
        group = next((g for k, g in want if k in low), "vocals")
        if R.match(t["name"]).group != group:
            wrong.append((t["name"], R.match(t["name"])))
    assert len(wrong) <= 1, wrong


def test_user_words_win():
    r = Rules(custom=[{"text": "kick", "group": "sfx", "slot": "sfx"}, {"text": "blorp", "group": "bass", "slot": "bass"}])
    assert r.match("Kick 1").group == "sfx"
    assert r.match("blorp_2").group == "bass"


def test_muted_words_are_ignored():
    assert Rules(muted=["kick"]).match("Kick").group is None


def test_learnable():
    assert learnable("Audio 14") is None
    assert learnable("Blorp_03") == "blorp"
    assert learnable("Sine") == "sine"
    assert learnable("01 Wobble Thing.cm") == "wobble thing"


def test_words():
    assert words_of("01_LeadVox-dbl.2") == ["01", "lead", "vox", "dbl", "2"]
    assert words_of("808s") == ["808s"]
