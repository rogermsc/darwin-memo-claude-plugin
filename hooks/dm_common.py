"""Shared helpers for the darwin-memo plugin hooks.

Python 3 stdlib only. Every hook reads one JSON object on stdin
(Claude Code's hook contract) and drives the darwin-memo CLI, which
prints one JSON object per ledger operation on stdout.

Store resolution (kept identical to mcp/launch.py):

1. DARWIN_MEMO_STORE, when set, wins.
2. Otherwise .darwin-memo/lessons.json relative to the project, taken
   from the hook payload's cwd, then CLAUDE_PROJECT_DIR, then the
   working directory.

Per-session sidecar state lives under .darwin-memo/sessions/:

- <session_id>.json           the open ticket, written at SessionStart
- <session_id>.signals.jsonl  deterministic outcome signals, appended
                              by the PostToolUse hook
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

SESSION_QUESTION = "what should this coding session keep in mind"
CLI_TIMEOUT_SECONDS = 20


def read_hook_input() -> dict:
    """Parse the hook payload from stdin; tolerate empty or bad input."""
    try:
        raw = sys.stdin.read()
    except OSError:
        return {}
    try:
        data = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def project_dir(hook_input: dict) -> Path:
    for candidate in (hook_input.get("cwd"), os.environ.get("CLAUDE_PROJECT_DIR")):
        if candidate:
            return Path(candidate)
    return Path.cwd()


def store_path(hook_input: dict) -> Path:
    override = os.environ.get("DARWIN_MEMO_STORE")
    if override:
        return Path(override).expanduser()
    return project_dir(hook_input) / ".darwin-memo" / "lessons.json"


def sessions_dir(store: Path) -> Path:
    return store.parent / "sessions"


def safe_session_id(hook_input: dict) -> str:
    sid = str(hook_input.get("session_id") or "unknown")
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in sid)[:80]


def ticket_path(store: Path, session_id: str) -> Path:
    return sessions_dir(store) / f"{session_id}.json"


def signals_path(store: Path, session_id: str) -> Path:
    return sessions_dir(store) / f"{session_id}.signals.jsonl"


def cli_argv() -> list[str]:
    exe = shutil.which("darwin-memo")
    if exe:
        return [exe]
    # Entry point not on PATH; the installed package still runs as a module.
    return [sys.executable, "-m", "darwin_memo"]


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        cli_argv() + list(args),
        capture_output=True,
        text=True,
        timeout=CLI_TIMEOUT_SECONDS,
    )


def run_ledger_json(store: Path, *args: str) -> dict | None:
    """One ledger operation; returns its JSON object, or None on any failure."""
    try:
        proc = run_cli("ledger", str(store), *args)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"darwin-memo plugin: CLI unavailable ({exc})", file=sys.stderr)
        return None
    if proc.returncode != 0:
        print(
            f"darwin-memo plugin: ledger {args[0]} failed: {proc.stderr.strip()}",
            file=sys.stderr,
        )
        return None
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError:
        print("darwin-memo plugin: ledger printed non-JSON output", file=sys.stderr)
        return None
    return out if isinstance(out, dict) else None
