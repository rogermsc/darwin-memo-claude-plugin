#!/usr/bin/env python3
"""PostToolUse (Bash): capture deterministic outcome signals.

This hook only records. It never settles; settlement happens once, in
session_end.py, from the full session record.

Claude Code's Bash tool_response contract, verified against installed
plugins and live transcripts on Claude Code 2.1.x:

- success: an object like {"stdout": ..., "stderr": ...,
  "interrupted": false, ...}; the exit code is 0 by construction.
- failure: a string starting "Error: Exit code N" followed by output.
- interrupted, aborted, or timed-out runs match neither rule and are
  skipped: a run that was cut short measured nothing.

Signals are appended to the session's sidecar as one JSON line per
observation. A single O_APPEND write per line keeps parallel tool
calls (PostToolUse may run concurrently) from corrupting the file.
"""

import json
import re
import sys
import time

import dm_common as dm

# Deterministic outcome commands. First match wins; the kind names the
# check so session_end.py can compare first and last exit codes per kind.
CHECK_PATTERNS = [
    ("pytest", re.compile(r"\bpytest\b")),
    ("npm-test", re.compile(r"\bnpm\s+(run\s+)?test\b")),
    ("cargo-test", re.compile(r"\bcargo\s+test\b")),
    ("go-test", re.compile(r"\bgo\s+test\b")),
    ("ruff", re.compile(r"\bruff\b")),
    ("eslint", re.compile(r"\beslint\b")),
    ("tsc", re.compile(r"\btsc\b")),
    ("mypy", re.compile(r"\bmypy\b")),
    ("make-test", re.compile(r"\bmake\s+test\b")),
]

EXIT_CODE_RE = re.compile(r"^Error: Exit code (\d+)")


def classify(command: str) -> str | None:
    for kind, pattern in CHECK_PATTERNS:
        if pattern.search(command):
            return kind
    return None


def exit_code_from_response(response) -> int | None:
    """Deterministic exit code, or None when the run measured nothing."""
    if isinstance(response, dict):
        if response.get("interrupted"):
            return None
        return 0
    if isinstance(response, str):
        match = EXIT_CODE_RE.match(response)
        if match:
            return int(match.group(1))
    return None


def main() -> int:
    data = dm.read_hook_input()
    if data.get("tool_name") != "Bash":
        return 0
    tool_input = data.get("tool_input") or {}
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str) or not command:
        return 0
    kind = classify(command)
    if kind is None:
        return 0
    code = exit_code_from_response(data.get("tool_response"))
    if code is None:
        return 0

    store = dm.store_path(data)
    session_id = dm.safe_session_id(data)
    if not dm.ticket_path(store, session_id).exists():
        # No open session ticket means nothing to attribute signals to.
        return 0

    line = json.dumps(
        {
            "ts": round(time.time(), 3),
            "kind": kind,
            "exit_code": code,
            "command": command[:200],
        }
    )
    with open(dm.signals_path(store, session_id), "a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
