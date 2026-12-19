"""Layer 1: one place where every tool call is audited and every error gets the same shape.

A failed tool call returns is_error with one JSON object as its text: {code, message, hint}.
`code` comes from the exception's `code` attribute, else from a "CODE: message" prefix.
"""
from __future__ import annotations

import json
import re
from typing import Any

from fastmcp.exceptions import NotFoundError, ToolError, ValidationError
from fastmcp.server.middleware import Middleware

from . import audit
from .settings import current_mode

_NOTHING = "Nothing was changed."
_CHECK = "Some changes may have been made: check with get_session_overview and tell the user."

HINTS = {
    "SANDBOX_VIOLATION": "Test mode only changes sessions under the sandbox folder. Do not work around this.",
    "NON_SANDBOX_SESSION_OPEN": "Ask the user to save and close their session. Never close it yourself.",
    "NO_SESSION_OPEN": "Open or create a session first.",
    "SESSION_ALREADY_OPEN": "Ask the user whether to save or discard it, then pass close_current.",
    "CLOSE_NEEDS_CHOICE": "Ask the user whether to save or discard, then pass close_current.",
    "ALREADY_EXISTS": "Pick another name or location. Nothing is ever overwritten.",
    "NAME_COLLISION": 'Pick other names, or call again with on_conflict="suffix".',
    "UNKNOWN_TRACKS": "Get exact track names from get_session_overview (case matters).",
    "UNKNOWN_TRACK": "Get exact track names from get_session_overview (case matters).",
    "UNKNOWN_SAMPLE": "Use an id returned by search_sample_catalog.",
    "MISSING_FILE": "Re-index: uv run python scripts/index_samples.py",
    "CATALOG_MISSING": "Build it: uv run python scripts/index_samples.py",
    "CONFIRM_TOKEN_REQUIRED": "Call update_tracks with delete=true and no token, show the user the plan, "
                              "then call again with the new token.",
    "INVALID_ARGUMENT": "Fix the arguments to match the tool's schema. " + _NOTHING,
    "PTSL_UNAVAILABLE": "Is Pro Tools running? A dialog open inside Pro Tools can also block it.",
    "PTSL_ERROR": "Pro Tools refused a command. " + _CHECK,
    "PARTIAL_LAYOUT": _CHECK,
    "DELETE_INCOMPLETE": _CHECK,
    "MARKER_VERIFY_FAILED": _CHECK,
    "SELECTION_MISMATCH": "No edit was made.",
    "IMPORT_FAILED": "Nothing was spotted; some files may already be in the session's clip list.",
    "UNEXPECTED_STATE": _CHECK,
    "INTERNAL_ERROR": _CHECK,
}

_PREFIX = re.compile(r"^([A-Z][A-Z0-9_]{3,}): (.*)$", re.S)


def error_envelope(exc: BaseException) -> dict:
    while isinstance(exc, ToolError) and exc.__cause__ is not None:
        exc = exc.__cause__
    message = str(exc)
    if isinstance(exc, ValidationError):
        code = "INVALID_ARGUMENT"
    elif isinstance(exc, NotFoundError):
        code = "UNKNOWN_TOOL"
    else:
        code = getattr(exc, "code", None)
        if not isinstance(code, str):
            found = _PREFIX.match(message)
            code = found.group(1) if found else "INTERNAL_ERROR"
        message = message.removeprefix(f"{code}: ")
        if code == "INTERNAL_ERROR":
            message = f"{type(exc).__name__}: {message}"
    # Codes without their own hint are refusals made before anything was touched.
    return {"code": code, "message": message, "hint": HINTS.get(code, _NOTHING)}


def summarize(result: Any) -> Any:
    """Short form of a tool result for the audit line: scalars kept, lists counted, no tokens."""
    if not isinstance(result, dict):
        return None
    out: dict[str, Any] = {}
    for key, value in result.items():
        if value in (None, [], {}) or key == "confirm_token":
            continue
        if isinstance(value, list):
            out[key] = f"{len(value)} item(s)"
        elif isinstance(value, dict):
            out[key] = {k: v for k, v in value.items() if k in ("name", "path")} or f"{len(value)} key(s)"
        elif isinstance(value, str):
            out[key] = value[:200]
        else:
            out[key] = value
    return out


class AuditAndErrors(Middleware):
    async def on_call_tool(self, context, call_next):
        inputs = dict(context.message.arguments or {})
        if inputs.get("confirm_token"):
            inputs["confirm_token"] = "***"
        with audit.tool_call(context.message.name, current_mode(), inputs) as rec:
            try:
                result = await call_next(context)
            except Exception as exc:
                raise ToolError(json.dumps(error_envelope(exc), ensure_ascii=False)) from exc
            rec["result"] = summarize(result.structured_content)
            return result
