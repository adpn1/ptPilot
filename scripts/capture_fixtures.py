"""Save raw PTSL read responses to tests/fixtures/<Command>.json (read-only, any open session).

    uv run python scripts/capture_fixtures.py

Only Get* commands are allowed here. Each file holds {command, request, response, captured, pt}.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import date
from pathlib import Path

os.environ.pop("PTMCP_MODE", None)

from protools_mcp import audit  # noqa: E402
from protools_mcp.ptsl_client import ProToolsClient, is_read_only  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"

READS: list[tuple[str, dict]] = [
    ("GetPTSLVersion", {}),
    ("GetSessionName", {}),
    ("GetSessionPath", {}),
    ("GetSessionSampleRate", {}),
    ("GetSessionBitDepth", {}),
    ("GetMainCounterFormat", {}),
    ("GetTrackList", {}),
]


def main() -> int:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    client = ProToolsClient(mode="test")
    written = []
    try:
        with audit.tool_call("script:capture_fixtures", "test", {}):
            client.connect()
            for command, body in READS:
                assert is_read_only(command), command
                resp = client._raw(command, body)  # noqa: SLF001 (script owns the raw capture)
                path = FIXTURES / f"{command}.json"
                path.write_text(json.dumps({
                    "command": command, "request": body, "response": resp,
                    "captured": date.today().isoformat(), "ptsl_version": client.ptsl_version,
                }, indent=2, ensure_ascii=False), encoding="utf-8")
                written.append(path.name)
    finally:
        client.close()
    print("\n".join(written))
    return 0


if __name__ == "__main__":
    sys.exit(main())
