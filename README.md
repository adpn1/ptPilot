# ptPilot

Sorts, colors and folders a messy Pro Tools session in one click, so you can get to the music.

![ptPilot](docs/media/pilot-pages.png)

- **Clean it up**: vocals, melodies, bass, drums and SFX, each in its own folder and color, in your order.
- **New song from stems**: drop a folder of WAV or AIFF files, get a sorted session.
- **Mystery tracks**: "Audio 14" gets played to you, with a guess. One key puts it in its place.
- **Safe**: your song is saved once, then ptPilot works in a copy called "Song (ptPilot)". Every clip, plug-in, mute and marker is compared afterwards, and so is the sound. **Undo** takes you back to the original.
- **House rules**: change the order, colors, folders and words it listens to.
- Nothing leaves your computer. No account, no AI service.

Needs Windows 10 or 11 and Pro Tools 2026 (built and tested with 2026.R1.1). Not affiliated with Avid.

**Status: early (0.2.0).** It has been tested on one Windows PC. Back up a song that matters before you sort it. There is no ready-made download yet: build it yourself, below. A Mac build exists but has not been tried with Pro Tools.

**Know before you sort**
- A track with several playlists keeps only the active one in the copy. ptPilot warns you. The original keeps them all.
- Folders that route audio are always kept. Plain folders are rebuilt.
- Sends that feed a sidechain are not tested yet.

**Build it yourself:** install [uv](https://docs.astral.sh/uv/) and Node 26, run `uv sync`, then in `app/` run `npm ci` and `npm run pack`. The installer lands in `app/release/ptPilot-Setup-0.2.0.exe`. It is not signed, so Windows may say "unknown publisher". `npm run demo` opens the app with a made-up song, without Pro Tools.

**Licence:** [MIT](LICENSE), for the code in this repo. It talks to Pro Tools through [py-ptsl](https://github.com/iluvcapra/py-ptsl) (BSD-3-Clause), a separate package that `uv sync` fetches. This repo contains no Avid SDK files, and Avid's own terms apply to Avid's software. "Pro Tools" and "Avid" are trademarks of Avid Technology, Inc.; ptPilot is not made, endorsed or supported by Avid.

---

The rest of this page is about the second thing in this repo: the server that lets Claude control Pro Tools.

# protools-mcp

A local MCP server that lets Claude control Avid Pro Tools: sessions, track layouts, markers,
selection edits, undo/redo, and placing library samples at exact Bars|Beats. It talks to Pro Tools
through Avid's scripting interface (PTSL) on this computer.

Built and tested on Windows 11 with Pro Tools 2026.R1.1.

## Setup

1. Install Pro Tools 2026 or later and start it.
2. Install [uv](https://docs.astral.sh/uv/): `winget install astral-sh.uv`, then reopen your terminal.
3. In the project folder, run `uv sync`. uv fetches Python 3.12; other versions do not work.
4. Copy `config\settings.example.json` to `config\settings.json` and set:
   - `sessions_root`: where new sessions are made.
   - `sandbox_root`: the only place test mode may change.
   - `sample_roots`: your sound library folders.
   - `sample_excludes`: folders inside them to skip (optional).
5. Index your sounds: `uv run python scripts/index_samples.py`.
6. Check the connection (changes nothing): `uv run python scripts/mcp_call.py get_session_overview "{}"`.

## Test mode and live mode

| Mode | How | What can change |
|---|---|---|
| test (default) | `PTMCP_MODE` not set | Only sessions under `sandbox_root`. Reads work on any session. |
| live | env `PTMCP_MODE=live` | Any session. |

Use live for your own work. Use test for anyone, or any agent, changing the code.

## Register the server

Replace `C:\path\to\protools-mcp` with this folder. If an app cannot find `uv`, use the full path to
`uv.exe` (`(Get-Command uv).Source` prints it).

**Claude Code, live (your real work):**

```powershell
claude mcp add --env PTMCP_MODE=live --scope user protools -- uv run --directory "C:\path\to\protools-mcp" protools-mcp
```

**Claude Desktop, live:** add this to `claude_desktop_config.json` (Settings, Developer, Edit Config),
then restart Claude Desktop.

```json
{
  "mcpServers": {
    "protools": {
      "command": "uv",
      "args": ["run", "--directory", "C:\\path\\to\\protools-mcp", "protools-mcp"],
      "env": { "PTMCP_MODE": "live" }
    }
  }
}
```

**Test entry:** `.mcp.json` in this folder already registers `protools-test` (no `PTMCP_MODE`) for
Claude Code sessions opened here. `.claude\settings.json` blocks the live `protools`
tools in Claude Code sessions opened in this folder, and only there.

## Using it

Open Pro Tools, then ask Claude in plain words:

- "What's in my open session?"
- "Make a new 48k session called Night Drive."
- "Add 8 blue stereo audio tracks named Drums, and a drum folder."
- "Put markers at bar 1 Intro and bar 9 Hook."
- "Find a short punchy kick and put it on Drums 01 at bars 1, 2, 3 and 4."
- "Undo that."

Ask for a "dry run" to see the plan before anything changes. If Pro Tools shows a dialog (for
example missing plugins), click it: Claude's request waits until you do.

## Tools

| Tool | Does | Safety |
|---|---|---|
| `get_session_overview` | Session facts and track list | Read only |
| `create_session` | New blank session | Never overwrites; asks save or discard for the open one |
| `create_session_from_template` | New session from an installed template | Same |
| `manage_session` | Open, save, save as, close | Same |
| `build_track_layout` | Many tracks, names, colours, folders | `dry_run`; stops on a name clash |
| `update_tracks` | Mute, solo, hide, deactivate, arm, delete | `dry_run`; delete needs a confirm token and cannot be undone |
| `search_sample_catalog` | Search your sound library | Read only; no Pro Tools needed |
| `manage_markers` | List, create, edit markers | `dry_run` |
| `set_selection_and_edit` | Select a range; duplicate, repeat, consolidate, fades | `dry_run` |
| `spot_audio_hits` | Place samples at exact positions | `dry_run`; each hit is read back |
| `session_history` | Undo, redo | See limits below |

A failed call returns `{"code", "message", "hint"}`.

Every call writes one line to `logs\audit-YYYYMMDD.jsonl`: time, tool, mode, inputs, each Pro Tools
command with its duration, and the result.

## Adding new sounds

```powershell
uv run python scripts/index_samples.py
```

Add `--full` to re-read every file. Unreadable files are listed in `logs\index_samples_report.json`.
Only WAV and AIFF are indexed.

## Known limits

Most come from what Pro Tools' scripting interface offers.

- **No routing.** Buses and track inputs or outputs cannot be set. Tracks in a routing folder still
  play to the main output until you route them by hand.
- **Undo is partial.** Clip edits and markers can be undone. Creating, deleting and muting tracks are
  not in the undo history: undo then reverts the edit made before, and can roll the track change
  back with it. Deleted tracks stay deleted. A new marker takes 2 undo steps.
- **Sample rate is fixed** once a session exists.
- **Plugins** cannot be inserted. Put them in a session template.
- **MIDI** is not supported yet.
- **Markers cannot be deleted.**
- **Spotting does not warn about overlaps**: Pro Tools offers no way to read clips on the timeline.

## Developing

Read `CLAUDE.md`. In `app/`, `npm test` runs the checks and the UI tests (demo mode, no Pro Tools).

```powershell
uv run pytest -q
```

```powershell
uv run python scripts/smoke_live.py --phase 1
```

Phases 2 to 5 change sessions under `sandbox_root` and need Pro Tools running with no other session
you care about.
