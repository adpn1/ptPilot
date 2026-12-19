# ptPilot and protools-mcp: rules for every agent

If `.planning/START_HERE.md` exists (the maintainer's local notes, not in git), read it first and only. Open other `.planning/` docs only when your task needs them.

## Safety (non-negotiable)
- Test mode is the default. The server leaves test mode only when env `PTMCP_MODE=live` is set, which only the user's real-use registrations do. Never set it yourself.
- In test mode, every mutating PTSL call (create/open/close/save session, track/clip/marker/selection edits, undo/redo) is refused unless the open session's path is under `sandbox_root` in `config/settings.json` (this repo's `Sessions\_sandbox\`). Read-only calls work on any session.
- Pro Tools holds one session at a time. Creating or opening a session closes the open one. If a non-sandbox session is open, STOP and ask the user to save and close it. Never close, save or switch away from it yourself.
- In this repo, use only the `protools-test` MCP server. The live server (`mcp__protools__*`) is denied in `.claude/settings.json`.
- Destructive ops (DeleteTracks, overwriting) need the two-step confirm token. Never add a bypass.

## Code
- Layers: `server.py` (FastMCP tools) -> `orchestrator.py` (+ `timing.py`, `catalog.py`) -> `ptsl_client.py`. Only `ptsl_client.py` imports `ptsl` or grpc.
- Keep the MCP surface small (about 12-15 declarative tools). No 1-to-1 PTSL wrapper tools.
- Never guess PTSL enum names or JSON payload shapes. Verify against the installed py-ptsl (`ptsl.PTSL_pb2`) or a live sandbox call, then record the shape as a fixture in `tests/fixtures/` (and in `.planning/PTSL_FACTS.md` if you have it). Fixtures hold made-up names and paths only, never a real session's.
- Commands missing from the py-ptsl `Engine` go through one raw helper in `ptsl_client.py` that calls `engine.client.run_command(pt.CommandId.<Name>, body_dict)`.
- Normalize paths with `pathlib.Path(...).resolve()`. Compare Windows paths case-insensitively (PTSL returns a lowercase drive letter, e.g. `e:\...`).
- Every MCP tool call writes one JSONL audit line under `logs/`.
- Run everything through uv: `uv run pytest -q`, `uv run python scripts/<name>.py`. Never use the system `python` (3.15 cannot install py-ptsl).
