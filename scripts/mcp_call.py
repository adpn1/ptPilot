"""End-to-end check: start the MCP server over stdio, call one tool, print the result.

    uv run python scripts/mcp_call.py get_session_overview "{}"
    uv run python scripts/mcp_call.py <tool> @args.json      # JSON from a file (PowerShell-safe)
    uv run python scripts/mcp_call.py --list                  # list tools
    uv run python scripts/mcp_call.py --registered <tool> ... # launch via the .mcp.json command
    uv run python scripts/mcp_call.py --seq @calls.json       # several calls in ONE server process

--seq takes a JSON list of {"tool": ..., "args": {...}, "expect_error": false}. The string
"$confirm_token" in args is replaced by the last confirm_token a call returned (delete tokens
live in the server process, so step 2 of a delete must run in the same process as step 1).

The server runs in test mode: PTMCP_MODE is never passed to it. Exit 1 when the tool errors.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from fastmcp import Client
from fastmcp.client.transports import StdioTransport

REPO = Path(__file__).resolve().parents[1]


def _transport(registered: bool) -> StdioTransport:
    # The stdio client passes only a whitelisted environment (PATH, APPDATA, ...),
    # so PTMCP_MODE cannot leak in from this shell.
    if registered:
        # Exactly the repo .mcp.json "protools-test" command (checks the registration itself).
        entry = json.loads((REPO / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["protools-test"]
        if "PTMCP_MODE" in (entry.get("env") or {}):
            raise SystemExit("protools-test must not set PTMCP_MODE")
        return StdioTransport(command=entry["command"], args=entry.get("args", []), cwd=str(REPO))
    # Default: same interpreter as this script (the project venv).
    return StdioTransport(command=sys.executable, args=["-m", "protools_mcp.server"], cwd=str(REPO))


def _parse_args(text: str | None) -> dict:
    if not text:
        return {}
    if text.startswith("@"):
        text = Path(text[1:]).read_text(encoding="utf-8")
    elif text == "-":
        text = sys.stdin.read()
    value = json.loads(text)
    if not isinstance(value, dict):
        raise SystemExit("tool arguments must be a JSON object")
    return value


def _subst(value, token):
    if value == "$confirm_token":
        return token
    if isinstance(value, dict):
        return {k: _subst(v, token) for k, v in value.items()}
    if isinstance(value, list):
        return [_subst(v, token) for v in value]
    return value


async def _run_seq(calls: list, registered: bool) -> int:
    token, failed = None, 0
    async with Client(_transport(registered), timeout=120) as client:
        for i, call in enumerate(calls, 1):
            result = await client.call_tool(call["tool"], _subst(call.get("args", {}), token),
                                            raise_on_error=False)
            payload = result.structured_content if result.structured_content is not None else                 [getattr(c, "text", str(c)) for c in result.content]
            if isinstance(payload, dict) and payload.get("confirm_token"):
                token = payload["confirm_token"]
            ok = result.is_error == bool(call.get("expect_error"))
            failed += not ok
            print(json.dumps({"call": i, "tool": call["tool"], "ok": ok, "is_error": result.is_error,
                              "result": payload}, indent=2, ensure_ascii=False, default=str))
    print(f"SEQ {'OK' if not failed else f'FAILED ({failed})'}: {len(calls)} calls", file=sys.stderr)
    return 1 if failed else 0


async def _run(tool: str | None, args: dict, list_only: bool, registered: bool) -> int:
    async with Client(_transport(registered), timeout=120) as client:
        if list_only:
            for t in await client.list_tools():
                print(f"{t.name}: {(t.description or '').splitlines()[0] if t.description else ''}")
            return 0
        result = await client.call_tool(tool, args, raise_on_error=False)
        if result.structured_content is not None:
            payload = result.structured_content
        else:
            payload = [getattr(c, "text", str(c)) for c in result.content]
        print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
        if result.is_error:
            print("TOOL ERROR", file=sys.stderr)
            return 1
        return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("tool", nargs="?")
    ap.add_argument("args", nargs="?", help="JSON object, @file.json, or - for stdin")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--seq", help="@file.json with a list of calls run in one server process")
    ap.add_argument("--registered", action="store_true",
                    help="launch the server with the repo .mcp.json protools-test command (uv run ...)")
    ns = ap.parse_args()
    if ns.seq:
        text = Path(ns.seq[1:]).read_text(encoding="utf-8") if ns.seq.startswith("@") else ns.seq
        return asyncio.run(_run_seq(json.loads(text), ns.registered))
    if not ns.list and not ns.tool:
        ap.error("tool is required (or --list)")
    return asyncio.run(_run(ns.tool, _parse_args(ns.args), ns.list, ns.registered))


if __name__ == "__main__":
    sys.exit(main())
