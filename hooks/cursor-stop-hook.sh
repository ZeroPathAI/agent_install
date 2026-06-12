#!/usr/bin/env bash
# Cursor stop hook (observational): scans the workspace's uncommitted Git diff
# with ZeroPath and logs findings under ~/.zeropath/logs/. Registered in
# ~/.cursor/hooks.json by the agent_install installer.
exec python3 "$(dirname "${BASH_SOURCE[0]}")/zeropath_hook.py" cursor-stop
