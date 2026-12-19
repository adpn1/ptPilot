"""timing.py: Bars|Beats / timecode / samples parsing and the GetTimeAsType converter."""
import json

import pytest

from protools_mcp import timing as tm
from conftest import FIXTURES


@pytest.mark.parametrize("text,expect", [
    ("9|1|000", (9, 1, 0)), ("9|1", (9, 1, 0)), ("    1| 3| 000", (1, 3, 0)),
    ("3|2|480", (3, 2, 480)), ("1|1|959", (1, 1, 959)), ("-2|1|000", (-2, 1, 0)),
])
def test_parse_bars_beats(text, expect):
    bb = tm.parse_bars_beats(text)
    assert (bb.bar, bb.beat, bb.ticks) == expect


@pytest.mark.parametrize("text", ["", "9", "9|0|000", "0|1|000", "1|1|960", "a|b|c", "1:00:00:00", "1|1|1|1"])
def test_parse_bars_beats_rejects(text):
    with pytest.raises(tm.TimeFormatError):
        tm.parse_bars_beats(text)


def test_format_bars_beats_pads_ticks():
    assert tm.format_bars_beats(tm.BarsBeats(9, 1, 5)) == "9|1|005"
    assert str(tm.parse_bars_beats("    12| 4| 120")) == "12|4|120"


@pytest.mark.parametrize("text,expect", [
    ("01:00:02:00", "01:00:02:00"), ("1:00:02:00", "01:00:02:00"),
    ("01:00:02;00", "01:00:02;00"), ("01:00:00:00.00", "01:00:00:00.00"),
])
def test_parse_timecode(text, expect):
    assert tm.parse_timecode(text) == expect


@pytest.mark.parametrize("text", ["01:00:02", "01:60:00:00", "01:00:61:00", "9|1|000", "x"])
def test_parse_timecode_rejects(text):
    with pytest.raises(tm.TimeFormatError):
        tm.parse_timecode(text)


def test_samples_and_normalize():
    assert tm.parse_samples(96000) == 96000
    assert tm.normalize(" 96000 ", "samples") == "96000"
    assert tm.normalize("9|1", "bars_beats") == "9|1|000"
    for bad in ("-1", "1.5", "abc"):
        with pytest.raises(tm.TimeFormatError):
            tm.parse_samples(bad)
    with pytest.raises(tm.TimeFormatError):
        tm.normalize("1", "feet")


def fake_convert(calls=None):
    """120 BPM 4/4 at 48 kHz, like the sandbox (verified: quarter = 24000, tick = 25 samples)."""
    def convert(text, src, dst):
        if calls is not None:
            calls.append((text, src, dst))
        if src == "TLType_BarsBeats" and dst == "TLType_Samples":
            bb = tm.parse_bars_beats(text)
            return str(((bb.bar - 1) * 4 + bb.beat - 1) * 24000 + bb.ticks * 25)
        if src == "TLType_Samples" and dst == "TLType_BarsBeats":
            s = int(text)
            beats, rest = divmod(s, 24000)
            bar, beat = divmod(beats, 4)
            return f"    {bar + 1}| {beat + 1}| {rest // 25:03d}"
        raise AssertionError((text, src, dst))
    return convert


def test_converter_round_trip_and_cache():
    calls = []
    conv = tm.TimeConverter(fake_convert(calls))
    assert conv.to_samples("9|1|000", "bars_beats") == 768000
    assert conv.to_samples("9|1", "bars_beats") == 768000  # same canonical text -> cached
    assert conv.from_samples(48000, "bars_beats") == "1|3|000"
    assert conv.to_samples("12345", "samples") == 12345
    assert len(calls) == 2


def test_converter_validates_before_calling_pro_tools():
    calls = []
    conv = tm.TimeConverter(fake_convert(calls))
    with pytest.raises(tm.TimeFormatError):
        conv.to_samples("9:1:000", "bars_beats")
    assert calls == []


def test_live_fixture_matches_expected_math():
    fx = json.loads((FIXTURES / "GetTimeAsType.json").read_text(encoding="utf-8"))
    assert fx["response"]["converted_location"]["location"] == "768000"
    fx2 = json.loads((FIXTURES / "GetTimeAsType_to_bars.json").read_text(encoding="utf-8"))
    assert str(tm.parse_bars_beats(fx2["response"]["converted_location"]["location"])) == "1|3|000"
