"""Timeline positions: parse and format Bars|Beats, timecode and samples.

Text handling is local and pure. Every conversion between formats goes through Pro Tools
(GetTimeAsType) via `TimeConverter`, so the session's tempo, meter and start time are always
honoured: there is no local tempo math here.

Kept free of audio logic on purpose (v2 MIDI seam): MIDI note placement will reuse it as is.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Literal

TimeFormat = Literal["bars_beats", "timecode", "samples"]

# Human format -> PTSL TimelineLocationType (verified in PTSL_pb2 and live).
TL_TYPES: dict[str, str] = {
    "bars_beats": "TLType_BarsBeats",
    "timecode": "TLType_TimeCode",
    "samples": "TLType_Samples",
}

TICKS_PER_BEAT = 960  # verified live: 1|1|001 = 25 samples at 120 BPM / 48 kHz

_BB = re.compile(r"^\s*(-?\d+)\s*\|\s*(\d+)\s*(?:\|\s*(\d+)\s*)?$")
_TC = re.compile(r"^\s*(\d{1,2})[:;](\d{2})[:;](\d{2})([:;])(\d{2})(?:\.(\d{1,2}))?\s*$")


class TimeFormatError(ValueError):
    """A position string does not match its declared format."""


@dataclass(frozen=True)
class BarsBeats:
    bar: int
    beat: int
    ticks: int = 0

    def __str__(self) -> str:
        return f"{self.bar}|{self.beat}|{self.ticks:03d}"


def parse_bars_beats(text: str) -> BarsBeats:
    """"9|1", "9|1|000", "    9| 1| 000" (Pro Tools' padded output) -> BarsBeats(9, 1, 0)."""
    m = _BB.match(str(text))
    if not m:
        raise TimeFormatError(f"'{text}' is not Bars|Beats. Use bar|beat|ticks, e.g. 9|1|000.")
    bar, beat, ticks = int(m[1]), int(m[2]), int(m[3] or 0)
    if bar == 0:
        raise TimeFormatError(f"'{text}': there is no bar 0 (bars count from 1).")
    if beat < 1:
        raise TimeFormatError(f"'{text}': beats count from 1.")
    if not 0 <= ticks < TICKS_PER_BEAT:
        raise TimeFormatError(f"'{text}': ticks must be 0-{TICKS_PER_BEAT - 1} ({TICKS_PER_BEAT} per beat).")
    return BarsBeats(bar, beat, ticks)


def format_bars_beats(bb: BarsBeats) -> str:
    return str(bb)


def parse_timecode(text: str) -> str:
    """"1:00:02:00" / "01:00:02;00" / "01:00:02:00.00" -> canonical "01:00:02:00" (";" kept
    for drop-frame, subframes kept when given)."""
    m = _TC.match(str(text))
    if not m:
        raise TimeFormatError(f"'{text}' is not timecode. Use HH:MM:SS:FF, e.g. 01:00:02:00.")
    hh, mm, ss, sep, ff, sub = int(m[1]), int(m[2]), int(m[3]), m[4], int(m[5]), m[6]
    if mm > 59 or ss > 59:
        raise TimeFormatError(f"'{text}': minutes and seconds must be 0-59.")
    out = f"{hh:02d}:{mm:02d}:{ss:02d}{sep}{ff:02d}"
    return f"{out}.{int(sub):02d}" if sub is not None else out


def parse_samples(value: str | int) -> int:
    text = str(value).strip()
    if not re.fullmatch(r"\d+", text):
        raise TimeFormatError(f"'{value}' is not a sample position (a whole number, 0 or more).")
    return int(text)


def normalize(value: str | int, fmt: str) -> str:
    """Validate `value` in format `fmt` and return the canonical text Pro Tools accepts."""
    if fmt == "bars_beats":
        return str(parse_bars_beats(str(value)))
    if fmt == "timecode":
        return parse_timecode(str(value))
    if fmt == "samples":
        return str(parse_samples(value))
    raise TimeFormatError(f"Unknown time format '{fmt}'. Use one of: {', '.join(TL_TYPES)}.")


def tl_type(fmt: str) -> str:
    try:
        return TL_TYPES[fmt]
    except KeyError:
        raise TimeFormatError(f"Unknown time format '{fmt}'. Use one of: {', '.join(TL_TYPES)}.") from None


# (location text, from TLType, to TLType) -> converted text, e.g. ProToolsClient.time_as
ConvertFn = Callable[[str, str, str], str]


class TimeConverter:
    """Converts positions through Pro Tools' GetTimeAsType. One instance per request: results
    are cached, so a tempo-map change between requests is never served stale."""

    def __init__(self, convert: ConvertFn):
        self._convert = convert
        self._cache: dict[tuple[str, str, str], str] = {}

    def _run(self, text: str, src: str, dst: str) -> str:
        key = (text, src, dst)
        if key not in self._cache:
            self._cache[key] = self._convert(text, tl_type(src), tl_type(dst))
        return self._cache[key]

    def to_samples(self, value: str | int, fmt: str) -> int:
        text = normalize(value, fmt)
        if fmt == "samples":
            return int(text)
        return parse_samples(self._run(text, fmt, "samples"))

    def from_samples(self, samples: int, fmt: str) -> str:
        if fmt == "samples":
            return str(int(samples))
        return normalize(self._run(str(int(samples)), "samples", fmt), fmt)
