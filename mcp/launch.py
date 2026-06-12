#!/usr/bin/env python3
"""Launch the bundled darwin-memo MCP server against the project store.

Store resolution, identical to the hooks in hooks/dm_common.py:

1. DARWIN_MEMO_STORE, when set, wins.
2. Otherwise .darwin-memo/lessons.json relative to the project
   (CLAUDE_PROJECT_DIR when available, the working directory otherwise).

The server itself comes from the darwin-memo package
(pip install "darwin-memo[mcp]>=0.5.0"); this launcher only resolves the
path and execs. Passing --memory explicitly beats relying on the
server's own DARWIN_MEMO_PATH variable, so one resolution rule covers
hooks and MCP alike.
"""

import os
import sys
from pathlib import Path


def resolve_store() -> Path:
    override = os.environ.get("DARWIN_MEMO_STORE")
    if override:
        return Path(override).expanduser()
    project = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    return Path(project) / ".darwin-memo" / "lessons.json"


def main() -> None:
    store = str(resolve_store())
    try:
        os.execvp("darwin-memo-mcp", ["darwin-memo-mcp", "--memory", store])
    except FileNotFoundError:
        # Entry point not on PATH; the installed package still runs as a module.
        os.execv(
            sys.executable,
            [sys.executable, "-m", "darwin_memo.mcp_server", "--memory", store],
        )


if __name__ == "__main__":
    main()
