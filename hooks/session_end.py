#!/usr/bin/env python3
"""SessionEnd: settle the session ticket from recorded signals.

Settlement rule, deterministic by construction. The model is never
consulted and the plugin never invents deltas:

- Signals are grouped by check kind (pytest, ruff, tsc, ...).
- Per kind, the first and last recorded exit codes of the session are
  compared. Fail then pass is one improvement; pass then fail is one
  regression. A kind seen once, or unchanged, contributes zero.
- delta = improvements minus regressions. With at least one signal the
  ticket settles at that delta; a measured net of zero (checks held
  steady) is a real measurement and settles as zero.
- With zero signals the ticket is abandoned: nothing was measured, and
  absence of measurement must never be settled as evidence.

After settlement the hook runs one ledger tick (the session boundary
is the natural upkeep point, matching the MCP server's own guidance)
and clears the sidecar. SessionEnd is the event installed plugins use
for end-of-session work; Stop fires after every assistant turn and
would settle one session many times over.
"""

import json
import sys

import dm_common as dm


def read_signals(signals_file) -> list[dict]:
    try:
        raw = signals_file.read_text(encoding="utf-8")
    except OSError:
        return []
    signals = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            sig = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(sig, dict):
            signals.append(sig)
    return signals


def settle_delta(signals: list[dict]) -> tuple[int, str]:
    """Net improvements minus regressions, plus a human-readable detail."""
    first: dict[str, int] = {}
    last: dict[str, int] = {}
    for sig in signals:
        kind = sig.get("kind")
        code = sig.get("exit_code")
        if not isinstance(kind, str) or not isinstance(code, int):
            continue
        first.setdefault(kind, code)
        last[kind] = code
    improvements = sorted(k for k in first if first[k] != 0 and last[k] == 0)
    regressions = sorted(k for k in first if first[k] == 0 and last[k] != 0)
    delta = len(improvements) - len(regressions)
    detail = (
        f"claude-code session: {len(improvements)} improved"
        f" ({', '.join(improvements) or 'none'}),"
        f" {len(regressions)} regressed"
        f" ({', '.join(regressions) or 'none'}),"
        f" {len(signals)} signals"
    )
    return delta, detail


def main() -> int:
    data = dm.read_hook_input()
    store = dm.store_path(data)
    session_id = dm.safe_session_id(data)
    ticket_file = dm.ticket_path(store, session_id)
    if not ticket_file.exists():
        return 0

    try:
        state = json.loads(ticket_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        state = {}
    ticket_id = state.get("ticket_id")
    signals_file = dm.signals_path(store, session_id)
    signals = read_signals(signals_file)

    if isinstance(ticket_id, str) and ticket_id:
        if signals:
            delta, detail = settle_delta(signals)
            dm.run_ledger_json(
                store, "settle", ticket_id, str(delta), "--detail", detail
            )
        else:
            dm.run_ledger_json(store, "abandon", ticket_id)
        # Session boundary: run upkeep so weak lessons starve on schedule.
        dm.run_ledger_json(store, "tick")

    # Clear the sidecar whether or not the CLI calls landed. A pending
    # ticket whose sidecar is gone expires later through
    # `darwin-memo ledger <store> tick --expire-after N`.
    for path in (signals_file, ticket_file):
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            print(f"darwin-memo plugin: could not remove {path}: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
