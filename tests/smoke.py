#!/usr/bin/env python3
"""End-to-end smoke test for the three hooks against a temporary store.

Simulates Claude Code's hook payloads exactly as observed on 2.1.x
(SessionStart source, PostToolUse tool_response shapes for success and
failure, SessionEnd reason) and asserts the deterministic settlement
contract:

- session with a fail-then-pass check settles at +1
- session with a pass-then-fail check settles at -1
- session with zero signals abandons (settles at zero with the
  ledger's "abandoned" detail), never as fabricated evidence

Requires darwin-memo on the path: pip install "darwin-memo>=0.5.0".
Stdlib only otherwise.
"""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / "hooks"
SESSION_QUESTION = "what should this coding session keep in mind"

CHECKS = 0


def ok(condition: bool, message: str) -> None:
    global CHECKS
    CHECKS += 1
    if not condition:
        print(f"FAIL: {message}", file=sys.stderr)
        sys.exit(1)
    print(f"ok: {message}")


def run_hook(script: str, payload: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(HOOKS / script)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=60,
    )


def darwin_memo(*args: str) -> subprocess.CompletedProcess:
    exe = shutil.which("darwin-memo")
    base = [exe] if exe else [sys.executable, "-m", "darwin_memo"]
    return subprocess.run(base + list(args), capture_output=True, text=True, timeout=60)


def ledger_json(store: Path, *args: str) -> dict:
    proc = darwin_memo("ledger", str(store), *args)
    ok(proc.returncode == 0, f"ledger {args[0]} exits 0 ({proc.stderr.strip()[:120]})")
    return json.loads(proc.stdout)


def settle_events(store: Path) -> list[dict]:
    events_file = store.with_suffix(".events.jsonl")
    if not events_file.exists():
        return []
    events = []
    for line in events_file.read_text(encoding="utf-8").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("event") == "settle":
            events.append(event)
    return events


def session_start(project: Path, session_id: str) -> str:
    proc = run_hook(
        "session_start.py",
        {
            "session_id": session_id,
            "cwd": str(project),
            "hook_event_name": "SessionStart",
            "source": "startup",
        },
    )
    ok(proc.returncode == 0, f"[{session_id}] SessionStart exits 0 ({proc.stderr[:120]})")
    output = json.loads(proc.stdout)
    context = output["hookSpecificOutput"]["additionalContext"]
    ok(
        output["hookSpecificOutput"]["hookEventName"] == "SessionStart",
        f"[{session_id}] output uses the SessionStart hookSpecificOutput shape",
    )
    ok(bool(context.strip()), f"[{session_id}] additionalContext is non-empty")
    sidecar = project / ".darwin-memo" / "sessions" / f"{session_id}.json"
    ok(sidecar.exists(), f"[{session_id}] sidecar ticket file written")
    ticket_id = json.loads(sidecar.read_text())["ticket_id"]
    ok(bool(ticket_id), f"[{session_id}] sidecar records an open ticket id")
    return ticket_id


def post_bash(project: Path, session_id: str, command: str, response) -> None:
    proc = run_hook(
        "post_tool_use.py",
        {
            "session_id": session_id,
            "cwd": str(project),
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": command},
            "tool_response": response,
        },
    )
    ok(proc.returncode == 0, f"[{session_id}] PostToolUse exits 0 for {command!r}")


def session_end(project: Path, session_id: str) -> None:
    proc = run_hook(
        "session_end.py",
        {
            "session_id": session_id,
            "cwd": str(project),
            "hook_event_name": "SessionEnd",
            "reason": "exit",
        },
    )
    ok(proc.returncode == 0, f"[{session_id}] SessionEnd exits 0 ({proc.stderr[:120]})")
    sessions = project / ".darwin-memo" / "sessions"
    ok(
        not (sessions / f"{session_id}.json").exists()
        and not (sessions / f"{session_id}.signals.jsonl").exists(),
        f"[{session_id}] sidecar cleared",
    )


PASS_RESPONSE = {"stdout": "5 passed", "stderr": "", "interrupted": False}
FAIL_RESPONSE = "Error: Exit code 1\n2 failed, 3 passed"


def main() -> int:
    project = Path(tempfile.mkdtemp(prefix="dm-plugin-smoke-"))
    store = project / ".darwin-memo" / "lessons.json"

    # Hook scripts must do nothing without a store.
    proc = run_hook(
        "session_start.py",
        {"session_id": "no-store", "cwd": str(project), "source": "startup"},
    )
    ok(
        proc.returncode == 0 and not proc.stdout.strip(),
        "SessionStart is silent when the project has no store",
    )

    # Seed the store. Sharing the session question's words guarantees the
    # lexical retriever surfaces the lesson, so decide is never silent here.
    added = ledger_json(
        store,
        "add",
        SESSION_QUESTION,
        "Run the full test suite before declaring a task done.",
    )
    ok(bool(added.get("entry_id")), "store seeded with one lesson")

    # Session 1: fail then pass settles at +1.
    ticket = session_start(project, "smoke-settle")
    post_bash(project, "smoke-settle", "pytest -q", FAIL_RESPONSE)
    post_bash(project, "smoke-settle", "git status", FAIL_RESPONSE)  # not a check
    post_bash(  # interrupted: measured nothing
        project,
        "smoke-settle",
        "pytest -q",
        {"stdout": "", "stderr": "", "interrupted": True},
    )
    post_bash(project, "smoke-settle", "pytest -q", PASS_RESPONSE)
    signals_file = project / ".darwin-memo" / "sessions" / "smoke-settle.signals.jsonl"
    signals = [json.loads(l) for l in signals_file.read_text().splitlines()]
    ok(len(signals) == 2, f"exactly the two deterministic signals recorded ({len(signals)})")
    ok(
        [s["exit_code"] for s in signals] == [1, 0],
        "signal exit codes parsed from both response shapes",
    )
    session_end(project, "smoke-settle")
    settled = {e["ticket"]: e for e in settle_events(store)}
    ok(ticket in settled, "session 1 ticket settled")
    ok(settled[ticket]["delta"] == 1, f"fail-then-pass settles at +1 ({settled[ticket]['delta']})")

    # Session 2: zero signals abandons, never settles as evidence.
    ticket = session_start(project, "smoke-abstain")
    session_end(project, "smoke-abstain")
    settled = {e["ticket"]: e for e in settle_events(store)}
    ok(ticket in settled, "session 2 ticket released")
    ok(
        settled[ticket]["delta"] == 0
        and "abandoned" in settled[ticket].get("detail", ""),
        "zero signals abandoned as abstained",
    )

    # Session 3: pass then fail settles at -1.
    ticket = session_start(project, "smoke-regress")
    post_bash(project, "smoke-regress", "ruff check .", PASS_RESPONSE)
    post_bash(project, "smoke-regress", "ruff check .", FAIL_RESPONSE)
    session_end(project, "smoke-regress")
    settled = {e["ticket"]: e for e in settle_events(store)}
    ok(ticket in settled, "session 3 ticket settled")
    ok(settled[ticket]["delta"] == -1, f"pass-then-fail settles at -1 ({settled[ticket]['delta']})")

    stats = ledger_json(store, "stats")
    ok(stats["pending_tickets"] == 0, "no pending tickets remain after all sessions")

    print(f"\nsmoke test passed: {CHECKS} checks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
