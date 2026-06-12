#!/usr/bin/env bash
# Removes the ZeroPath coding-agent integration installed by install.sh:
# MCP server registrations, stop hooks, and managed guidance blocks for
# Claude Code, Codex, and Cursor, plus ~/.zeropath. Credentials at
# ~/.config/zeropath/credentials.json are kept unless --purge is passed
# (the zeropath CLI uses them independently of the agent integration).
set -euo pipefail

ZEROPATH_HOME="${ZEROPATH_HOME:-$HOME/.zeropath}"
PURGE=false
[ "${1:-}" = "--purge" ] && PURGE=true

command -v python3 >/dev/null || { echo "error: python3 is required" >&2; exit 1; }

strip_managed_block() { # $1: file
  [ -f "$1" ] || return 0
  TARGET="$1" python3 <<'PY'
import os
begin, end = "<!-- BEGIN ZEROPATH AGENT INTEGRATION -->", "<!-- END ZEROPATH AGENT INTEGRATION -->"
path = os.environ["TARGET"]
text = open(path, encoding="utf-8").read()
if begin in text and end in text:
    head, _, rest = text.partition(begin)
    _, _, tail = rest.partition(end)
    open(path, "w", encoding="utf-8").write(head.rstrip() + "\n" + tail.lstrip())
    print(f"  removed guidance block from {path}")
PY
}

remove_json_entries() { # $1: file, $2: python snippet operating on `config`
  [ -f "$1" ] || return 0
  TARGET="$1" SNIPPET="$2" python3 <<'PY'
import json, os
path = os.environ["TARGET"]
config = json.load(open(path))
exec(os.environ["SNIPPET"])
json.dump(config, open(path, "w"), indent=2)
PY
}

echo "==> Claude Code"
remove_json_entries "$HOME/.claude.json" '
removed = config.get("mcpServers", {}).pop("zeropath", None)
if removed is not None: print("  removed MCP server from ~/.claude.json")'
remove_json_entries "$HOME/.claude/settings.json" '
stop = config.get("hooks", {}).get("Stop", [])
kept = [m for m in stop if "zeropath" not in json.dumps(m)]
if len(kept) != len(stop):
    config["hooks"]["Stop"] = kept
    print("  removed Stop hook from ~/.claude/settings.json")'
strip_managed_block "$HOME/.claude/CLAUDE.md"

echo "==> Codex"
if [ -f "$HOME/.codex/config.toml" ]; then
  TARGET="$HOME/.codex/config.toml" python3 <<'PY'
import os
path = os.environ["TARGET"]
text = open(path, encoding="utf-8").read()
# Drop the [mcp_servers.zeropath] table and its .env subtable: skip every
# line from one of those headers until the next table header.
kept, skipping = [], False
for line in text.splitlines():
    stripped = line.strip()
    if stripped in ("[mcp_servers.zeropath]", "[mcp_servers.zeropath.env]"):
        skipping = True
        continue
    if skipping and stripped.startswith("["):
        skipping = False
    if not skipping:
        kept.append(line)
pruned = "\n".join(kept).strip()
pruned = pruned + "\n" if pruned else ""
if pruned != text:
    open(path, "w", encoding="utf-8").write(pruned)
    print("  removed MCP server from ~/.codex/config.toml")
PY
fi
strip_managed_block "$HOME/.codex/AGENTS.md"

echo "==> Cursor"
remove_json_entries "$HOME/.cursor/mcp.json" '
removed = config.get("mcpServers", {}).pop("zeropath", None)
if removed is not None: print("  removed MCP server from ~/.cursor/mcp.json")'
remove_json_entries "$HOME/.cursor/hooks.json" '
stop = config.get("hooks", {}).get("stop", [])
kept = [h for h in stop if "zeropath" not in json.dumps(h)]
if len(kept) != len(stop):
    config["hooks"]["stop"] = kept
    print("  removed stop hook from ~/.cursor/hooks.json")'
echo "  note: per-project .cursor/rules/zeropath.mdc files are not tracked; delete them manually."

echo "==> Removing $ZEROPATH_HOME"
rm -rf "$ZEROPATH_HOME"

if $PURGE; then
  rm -f "${XDG_CONFIG_HOME:-$HOME/.config}/zeropath/credentials.json"
  echo "==> Removed stored credentials"
fi

echo "Done."
