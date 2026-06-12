#!/usr/bin/env bash
# Claude Code Stop hook: scans the workspace's uncommitted Git diff with
# ZeroPath. Registered in ~/.claude/settings.json by the agent_install
# installer. All behavior lives in zeropath_hook.py.
exec python3 "$(dirname "${BASH_SOURCE[0]}")/zeropath_hook.py" claude-stop
