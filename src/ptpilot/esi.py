"""Reads the text Pro Tools exports about a session: clips, plug-ins, start time."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass


@dataclass(frozen=True)
class Clip:
    channel: int
    name: str
    start: int
    end: int
    state: str

    @property
    def base(self) -> str:
        """Name without the number Pro Tools changes on import: 'Kick-07.L' -> 'Kick.L'."""
        return re.sub(r"-\d+(\.[A-Za-z]{1,3})?$", lambda m: m.group(1) or "", self.name)


def start_time(text: str) -> str:
    m = re.search(r"SESSION START TIMECODE:\s*(\d+)\D(\d+)\D(\d+)\D(\d+)", text)
    return ":".join(m.groups()) if m else "00:00:00:00"


def clips(text: str) -> dict[str, list[Clip]]:
    """Audio track name -> its clips. Format suffixes such as ' (Stereo)' are cut from the names."""
    body = re.split(r"^M A R K E R S", text, flags=re.M)[0]
    out: dict[str, list[Clip]] = {}
    for part in re.split(r"^TRACK NAME:\t", body, flags=re.M)[1:]:
        lines = re.split(r"[\r\n]+", part)
        name = re.sub(r" \((Stereo|Mono|Quad|LCRS?|\d[\d. ]*[^()]*)\)$", "", lines[0]).strip()
        rows = []
        for line in lines[1:]:
            c = [x.strip() for x in line.split("\t")]
            if len(c) >= 6 and c[0].isdigit() and c[1].isdigit() and c[3].lstrip("-").isdigit() and c[4].lstrip("-").isdigit():
                rows.append(Clip(int(c[0]), c[2], int(c[3]), int(c[4]), c[6] if len(c) > 6 else ""))
        out[name] = rows
    return out


def notes(text: str) -> dict[str, tuple[str, str]]:
    """Track name -> (comments, user delay)."""
    body = re.split(r"^M A R K E R S", text.replace("\r\n", "\n").replace("\r", "\n"), flags=re.M)[0]
    out = {}
    for part in re.split(r"^TRACK NAME:\t", body, flags=re.M)[1:]:
        m = re.search(r"^COMMENTS:\t(.*?)^USER DELAY:\t([^\n]*)", part, flags=re.S | re.M)
        if m:
            out[part.split("\n", 1)[0].strip()] = (m[1].strip(), m[2].strip())
    return out


def plugins(text: str) -> Counter:
    """(plug-in, format, channels, '3 active') -> count. Maker names are dropped: their order changes."""
    m = re.search(r"P L U G - I N S.*?\n(.*?)(?=^T R A C K|^M A R K E R S|\Z)", text.replace("\r", "\n"), flags=re.S | re.M)
    out: Counter = Counter()
    for line in (m.group(1) if m else "").split("\n"):
        c = [x.strip() for x in line.split("\t")]
        if len(c) >= 6 and c[1] and c[1] != "PLUG-IN NAME":
            out[(c[1], c[3], c[4], c[5])] += 1
    return out


def instances(text: str) -> list[int]:
    """How many of each plug-in, from '3 active'."""
    return [int(m.group()) * n for (_, _, _, count), n in plugins(text).items() if (m := re.match(r"\d+", count))]
