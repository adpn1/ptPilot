"""Track name -> group and slot. Pure text rules, no Pro Tools.

A name is split into words. Every known phrase found in it is a hit with a weight:
  4 the user's own words, 3 names an instrument, 2 usually does, 1 only a hint (song parts, "lead").
The heaviest hit wins, then the one with more words. A tie between two groups means "ask the user".
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# (group id, slot id, slot label, weight 3 words, weight 2 words, weight 1 words)
_TABLE: list[tuple[str, str, str, str, str, str]] = [
    ("vocals", "vocals", "Vocals",
     "vocal, vox, voc, vocs, voice, lead vocal, lead vox, ld vox, ldv, lv, bv, bvs, bgv, bgvs, bg vox, bg vocal, backing vocal, "
     "backing vox, backup vox, adlib, ad lib, harmony vocal, harmony vox, choir, acapella, a capella, acappella, rap, "
     "singer, vocoder, vocal chop, vox chop, vocal loop, vox loop, vocal fx, vox fx, vocal pad, vox pad, vocal bass, beatbox, "
     "talkbox, spoken word, voiceover, narration, narrator, dialogue, dialog, podcast, whisper, shout, gang vocal, crowd vocal",
     "harmony, harmonies, harm, harms, backing, bgs, dbl, double, doubles, stack, stacks, chant, scream",
     "verse, hook, chorus, pre chorus, prechorus, bridge, refrain, outro, intro, main, comp, ld"),

    ("melodies", "keys", "Keys",
     "piano, pianos, pno, grand piano, upright piano, epiano, e piano, ep, electric piano, rhodes, wurli, wurly, wurlitzer, organ, "
     "hammond, b3, clav, clavinet, clavi, harpsichord, celesta, celeste, keyboard, keyscape, accordion, harmonium, mellotron, "
     "toy piano, felt piano, piano lead, piano pad, dx7",
     "keys, key, kbd, chord, chords, stab, stabs", ""),
    ("melodies", "guitars", "Guitars",
     "guitar, guitars, gtr, gtrs, guit, gt, gtar, acoustic guitar, electric guitar, acgt, acgtr, egtr, agtr, strat, stratocaster, "
     "telecaster, les paul, nylon, ukulele, uke, banjo, mandolin, sitar, slide guitar, pedal steel, lap steel, bass and guitar, "
     "12 string, twelve string",
     "tele, strum, strums, strumming, chug, chugs, power chords, powerchords, riff", "acoustic, electric, clean, dist"),
    ("melodies", "synths", "Synths",
     "synth, synths, syn, synthesizer, juno, jupiter, serum, omnisphere, omni, massive, sylenth, diva, nexus, moog lead, arp, arps, "
     "arpeggio, arpeggiator, pluck, plucks, supersaw, super saw, saw lead, synth lead, lead synth, synth pad, pad, pads, synth pluck, "
     "synth keys, synth string, synth brass, prophet, oberheim, virus, vital, xpand, electra, kontakt, drone",
     "saw, square, wavetable, sequence, seq, poly, atmo pad, texture, ambient", "lead, leads"),
    ("melodies", "strings", "Strings",
     "string, strings, violin, violins, vln, vlns, viola, violas, vla, cello, cellos, celli, vc, contrabass, harp, orchestra, orch, "
     "orchestral, quartet, pizz, pizzicato, spiccato, string pad, string ensemble, erhu, koto",
     "staccato, legato, tremolo", ""),
    ("melodies", "winds", "Brass & winds",
     "brass, horn, horns, trumpet, trumpets, tpt, trombone, trombones, tbn, tuba, sax, saxes, saxophone, flugelhorn, flute, flutes, "
     "clarinet, oboe, bassoon, piccolo, recorder, whistle, harmonica, pan flute, woodwind, woodwinds, brass stab, horn stab, ocarina",
     "winds", ""),
    ("melodies", "other", "Other melodies",
     "melody, melodies, mel, mels, melodic, bell, bells, music box, marimba, vibraphone, vibes, xylophone, glockenspiel, glock, "
     "kalimba, steel drum, steel drums, steel pan, chime, chimes, sample loop, melody loop, "
     "counter melody, countermelody, instrumental",
     "sample, samples, music, theme, motif, topline, tune", ""),

    ("bass", "bass", "Bass",
     "bass, basses, bs gtr, bass guitar, bass gtr, guitar bass, sub bass, subbass, 808, 808s, 808 bass, reese, reece, synth bass, "
     "bass synth, bassline, bass line, moog bass, upright bass, double bass, acid bass, 303, logs, log drum, bass di, sub di, "
     "bass amp, bass pad, bass lead, bass pluck, bass loop, pbass, p bass, jbass, j bass, bass strings",
     "sub, subs, moog, low end, lowend", "low, di"),

    ("drums", "kick", "Kick",
     "kick, kicks, kik, kck, kk, kd, bd, bass drum, kick drum, sub kick, kick sub, kick bass, 808 kick, kick 808, kick in, kick out, "
     "909 kick, four on the floor",
     "", "bdrum"),
    ("drums", "hihat", "Hi-hat",
     "hi hat, hi hats, hihat, hihats, hat, hats, hh, hhs, ch, closed hat, closed hats, closed hh, closed hi hat, hat roll, "
     "hat rolls, hat loop, hi hat loop, hh loop, pedal hat, 808 hat",
     "", "cl"),
    ("drums", "clap", "Clap",
     "clap, claps, clp, snap, snaps, finger snap, snare clap, clap snare, clap snap, clap loop, 808 clap, handclap, hand clap",
     "", ""),
    ("drums", "snare", "Snare",
     "snare, snares, snr, sn, sd, snare drum, snare top, snare bottom, snare btm, snare roll, snare fill, rim, rimshot, rim shot, "
     "sidestick, side stick, cross stick, snare loop, 808 snare",
     "", ""),
    ("drums", "openhat", "Open hat",
     "open hat, open hats, open hh, op hat, o hat, o hats, open hi hat, open hihat, ohat, ohats, hat open, hh open, hihat open, hi hat open, oh hat",
     "", "open"),
    ("drums", "perc", "Perc",
     "perc, percs, percussion, tom, toms, rack tom, floor tom, crash, crashes, cymbal, cymbals, cym, cyms, ride, china, splash, "
     "shaker, shakers, shkr, shake, tamb, tambo, tambourine, conga, congas, bongo, bongos, cowbell, timbale, timbales, djembe, "
     "tabla, cajon, clave, claves, guiro, maracas, triangle, woodblock, wood block, cabasa, agogo, taiko, timpani, timp, drum, "
     "drums, drm, drms, drum loop, drum fill, drum roll, drum bus, drum room, drum kit, drumkit, kit, breakbeat, break beat, "
     "amen, top loop, tops, perc loop, percussion loop, overhead, overheads, oh, ohs, hat tom, ghost perc, rev crash, "
     "reverse crash, rev cymbal, reverse cymbal, crash fx, beat loop, beats, beat",
     "fill, fills, room, rooms, rm, groove, tick, ticks, click loop, loop kit", "top, loop"),

    ("sfx", "sfx", "SFX",
     "sfx, fx, riser, risers, uplifter, downlifter, lifter, sweep, sweeps, whoosh, woosh, swoosh, swish, impact, impacts, sub drop, "
     "subdrop, bass drop, braam, stinger, foley, ambience, ambiance, soundscape, vinyl, crackle, white noise, noise, noise sweep, "
     "glitch, glitches, transition, transitions, tape stop, downer, build up, buildup, siren, gunshot, gun shot, explosion, laser, "
     "lazer, record scratch, scratch, scratches, airhorn, air horn, reverse fx, rev fx, ear candy, earcandy, field recording, "
     "rain, thunder, wind noise, footsteps, sound effect, sound effects, producer tag, static, rumble",
     "atmos, atmosphere, atmo, boom, hit, hits, drop, texture fx, tag, effect, effects, zap, crowd, birds, fire, water",
     "reverse, rev, verb, delay, echo"),
]

# Guide tracks: kept at the bottom, never asked about.
_REFERENCE = {"ref", "refs", "reference", "rough mix", "ruff mix", "rough", "ref mix", "mix ref", "guide", "guide track", "2 track", "2track",
              "click", "click track", "metronome", "mix print", "print mix", "master print", "mixdown", "2pip"}

# Words that say nothing about the instrument, so a rule must never be learned from them alone.
GENERIC = {"audio", "track", "trk", "inst", "instrument", "midi", "new", "bounce", "bounced", "final", "take", "rec", "recording",
           "untitled", "file", "stem", "stems", "mono", "stereo", "copy", "dup", "cm", "edit", "edited", "print", "printed", "committed",
           "wav", "aif", "aiff", "export", "mix", "mixdown", "master", "bip", "render", "rendered", "consolidated", "ver", "version",
           "left", "right", "mid", "side", "l", "r", "m", "s", "a", "b", "the", "and", "of", "no", "bpm", "maj", "min", "low", "hi", "high",
           "sm", "lg", "layer", "main", "alt", "old", "raw", "dry", "wet", "comp", "grp", "aux", "bus", "v"}

_KEEP_DIGITS = {"808", "808s", "909", "303", "12", "2", "b3", "dx7"}


@dataclass(frozen=True)
class Slot:
    group: str
    id: str
    label: str


SLOTS: list[Slot] = [Slot(g, s, label) for g, s, label, *_ in _TABLE]


@dataclass(frozen=True)
class Match:
    group: str | None
    slot: str | None = None
    word: str | None = None       # the phrase that decided it
    weight: int = 0
    reference: bool = False
    tied: tuple[str, ...] = ()    # groups that tied


def words_of(name: str) -> list[str]:
    """'01_LeadVox-dbl.2' -> ['01', 'lead', 'vox', 'dbl', '2']. Keeps 808 and b3 whole."""
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", name)
    s = re.sub(r"([A-Z]+)([A-Z][a-z]{2,})", r"\1 \2", s).lower()
    s = re.sub(r"['’]", "", s)
    out: list[str] = []
    for part in re.findall(r"[^\W_]+", s):
        if part in _KEEP_DIGITS:
            out.append(part)
            continue
        out.extend(re.findall(r"808s?|909|303|\d+|[^\W\d_]+", part))
    return out


def _phrase(text: str) -> tuple[str, ...]:
    return tuple(words_of(text))


def _split(cell: str) -> list[str]:
    return [w.strip() for w in cell.split(",") if w.strip()]


_BUILTIN: dict[tuple[str, ...], tuple[str, str, int]] = {}
for _g, _s, _label, _w3, _w2, _w1 in _TABLE:
    for _weight, _cell in ((3, _w3), (2, _w2), (1, _w1)):
        for _w in _split(_cell):
            _BUILTIN.setdefault(_phrase(_w), (_g, _s, _weight))
_REF = {_phrase(w) for w in _REFERENCE}
# Long single words also match when glued to something else ("kickdrum", "basscomp").
_GLUE = sorted(((p[0], v) for p, v in _BUILTIN.items() if len(p) == 1 and len(p[0]) >= 4 and v[2] == 3 and p[0].isalpha()),
               key=lambda x: -len(x[0]))


def builtin_words() -> list[dict]:
    """Every built-in word, for the settings page."""
    return [{"text": w, "group": g, "slot": s}
            for g, s, _l, *cells in _TABLE for cell in cells for w in _split(cell)]


def normalize_word(text: str) -> str:
    return " ".join(_phrase(text))


def learnable(name: str) -> str | None:
    """The phrase worth remembering from a track name, or None when it is too generic ('Audio 14')."""
    words = [w for w in words_of(name) if not w.isdigit() or w in _KEEP_DIGITS - {"12", "2"}]
    if not any(w not in GENERIC and len(w) >= 2 for w in words):
        return None
    while words and words[-1] in GENERIC:
        words.pop()
    while words and words[0] in GENERIC:
        words.pop(0)
    return " ".join(words[:4]) or None


class Rules:
    """Built-in words plus the user's. `custom`: [{text, group, slot}]. `muted`: built-in words switched off."""

    def __init__(self, custom: list[dict] | None = None, muted: list[str] | None = None,
                 groups: set[str] | None = None):
        self._groups = groups
        off = {_phrase(m) for m in muted or []}
        self._words = {p: v for p, v in _BUILTIN.items() if p not in off and (groups is None or v[0] in groups)}
        self._glue = [(w, v) for w, v in _GLUE if (w,) in self._words]
        for c in custom or []:
            p = _phrase(c["text"])
            if p and (groups is None or c["group"] in groups):
                self._words[p] = (c["group"], c.get("slot") or c["group"], 4)
        self._longest = max((len(p) for p in self._words), default=1)

    def match(self, name: str) -> Match:
        words = words_of(name)
        hits: list[tuple[int, int, int, str, str, str]] = []  # weight, words, -start, group, slot, phrase
        taken: list[tuple[int, int]] = []
        for size in range(min(self._longest, len(words)), 0, -1):
            for i in range(len(words) - size + 1):
                if any(a <= i and i + size <= b for a, b in taken):
                    continue  # part of a longer phrase: "bass" inside "bass drum"
                p = tuple(words[i:i + size])
                v = self._words.get(p) or (self._words.get((p[0][:-1],)) if size == 1 and len(p[0]) > 4 and p[0][-1] == "s" else None)
                if v:
                    hits.append((v[2], size, -i, v[0], v[1], " ".join(p)))
                    taken.append((i, i + size))
        is_ref = any(tuple(words[i:i + n]) in _REF for n in (1, 2) for i in range(len(words) - n + 1))
        if is_ref and not any(h[0] == 4 for h in hits):
            return Match(None, reference=True)
        if not any(h[0] >= 2 for h in hits):
            for i, w in enumerate(words):
                for g, v in self._glue:
                    if len(w) > len(g) and (w.startswith(g) or w.endswith(g)):
                        hits.append((3, 1, -i, v[0], v[1], g))
                        break
                if not hits and w.endswith("pad") and len(w) > 3 and "pad" in {x for p in self._words for x in p}:
                    hits.append((2, 1, -i, "melodies", "synths", "pad"))
        if not hits:
            return Match(None)
        top = max(h[:2] for h in hits)
        best = [h for h in hits if h[:2] == top]
        groups = list(dict.fromkeys(h[3] for h in sorted(best, key=lambda h: -h[2])))
        if len(groups) > 1:
            return Match(None, weight=top[0], tied=tuple(groups))
        w = max(best, key=lambda h: h[2])
        return Match(w[3], w[4], w[5], w[0])
