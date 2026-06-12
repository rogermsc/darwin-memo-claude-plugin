#!/usr/bin/env python3
"""SessionStart: consult the lesson store and open the session ticket.

When the project has a store (.darwin-memo/lessons.json, or wherever
DARWIN_MEMO_STORE points), this hook:

1. mints one ledger decide ticket for the session question, so the
   lessons surfaced here are on the hook for this session's measured
   outcome;
2. injects the rendered lessons as additionalContext, using the
   Claude Code SessionStart output shape observed in installed plugins
   (hookSpecificOutput.additionalContext);
3. records the open ticket id in a sidecar file under
   .darwin-memo/sessions/ for the PostToolUse and SessionEnd hooks.

No store means no output and no writes: the plugin never creates a
store uninvited. A re-fired SessionStart (resume, clear, compact)
reuses the session's existing ticket instead of minting another.
"""

import json
import sys

import dm_common as dm


def render_lessons(store) -> str:
    """Budget-capped lesson rendering for context injection."""
    # Preferred path: `darwin-memo render`, the budget-capped MEMORY.md
    # renderer (feat/render-memory-budget).
    try:
        proc = dm.run_cli("render", str(store))
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except Exception:
        return ""
    # Fallback until `darwin-memo render` is in a released version:
    # format the `top --json` leaderboard by hand. Remove this whole
    # block (and the try above becomes the only path) once render ships.
    # On v0.5.0, which predates the observe commands, this also fails
    # and the context degrades gracefully to the decide answer alone.
    try:
        proc = dm.run_cli("top", str(store), "--json", "--limit", "10")
    except Exception:
        return ""
    if proc.returncode != 0:
        return ""
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return ""
    lines = [
        f"- [balance {row.get('balance')}] {row.get('question')}"
        for row in data.get("entries", [])
        if isinstance(row, dict)
    ]
    if not lines:
        return ""
    return "Top surviving lessons (questions this store can answer):\n" + "\n".join(
        lines
    )


def load_existing_ticket(ticket_file) -> str | None:
    try:
        state = json.loads(ticket_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    ticket_id = state.get("ticket_id")
    return ticket_id if isinstance(ticket_id, str) and ticket_id else None


def open_ticket(store, ticket_file, session_id: str) -> tuple[str | None, str | None]:
    """Mint the session's decide ticket; returns (ticket_id, answer)."""
    decided = dm.run_ledger_json(store, "decide", dm.SESSION_QUESTION)
    if decided is None:
        return None, None
    ticket_id = decided.get("ticket_id")
    answer = decided.get("answer")
    if not ticket_id:
        # Silent decide: the store had nothing relevant, so there is no
        # ticket to settle and the other hooks stay dormant.
        return None, answer if isinstance(answer, str) else None
    sessions = dm.sessions_dir(store)
    sessions.mkdir(parents=True, exist_ok=True)
    gitignore = sessions / ".gitignore"
    if not gitignore.exists():
        # Sidecar state is transient per-session scratch; keep it out of
        # the host repo even when .darwin-memo/ itself is committed.
        gitignore.write_text("*\n", encoding="utf-8")
    ticket_file.write_text(
        json.dumps(
            {
                "ticket_id": ticket_id,
                "question": dm.SESSION_QUESTION,
                "session_id": session_id,
                "store": str(store),
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return ticket_id, answer if isinstance(answer, str) else None


def main() -> int:
    data = dm.read_hook_input()
    store = dm.store_path(data)
    if not store.exists():
        return 0

    session_id = dm.safe_session_id(data)
    ticket_file = dm.ticket_path(store, session_id)

    answer = None
    if ticket_file.exists():
        ticket_id = load_existing_ticket(ticket_file)
    else:
        ticket_id, answer = open_ticket(store, ticket_file, session_id)

    parts = [
        "# darwin-memo lessons",
        f"Outcome-settled lessons from this project's store ({store}).",
    ]
    if answer:
        parts.append(f'Best current answer to "{dm.SESSION_QUESTION}":\n{answer}')
    rendered = render_lessons(store)
    if rendered:
        parts.append(rendered)
    if ticket_id:
        parts.append(
            "An outcome ticket is open for this session. The plugin settles "
            "it automatically at session end from deterministic signals "
            "(test and linter exit codes recorded during the session). Do "
            "not settle or abandon this ticket yourself, and never invent "
            "outcome deltas: settlement is measurement, not judgment."
        )

    if not answer and not rendered and not ticket_id:
        return 0

    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": "\n\n".join(parts),
                }
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
