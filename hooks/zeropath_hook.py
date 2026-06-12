#!/usr/bin/env python3
"""ZeroPath coding-agent hook engine.

Invoked by agent lifecycle hooks (Claude Code Stop, Cursor stop) with the
agent's hook payload on stdin. Scans the workspace's uncommitted Git diff via
the `zeropath` CLI (`scan-code`, the On-Demand Code Scan API) and reports
findings back using each agent's hook protocol:

  zeropath_hook.py claude-stop   Claude Code Stop hook. In monitoring mode
                                 (default) findings are surfaced to the user
                                 as a system message. In blocking mode
                                 (ZEROPATH_BLOCKING_STOP_HOOKS=true) findings
                                 at or above the severity threshold block the
                                 stop and are fed back to Claude to remediate.
  zeropath_hook.py cursor-stop   Cursor stop hook. Observational only: Cursor
                                 stop hooks cannot block, so findings are
                                 logged under ~/.zeropath/logs/.

Design constraints:
  - Fail open. A scan failure (network, auth, timeout) must never break the
    user's agent session; it is reported as a message and the hook exits 0.
  - Don't rescan unchanged diffs. The diff hash is cached per workspace so a
    conversation turn with no new code changes doesn't pay scan latency.
  - Bounded remediation loops. Blocking decrements a per-session budget
    (ZEROPATH_HOOK_MAX_BLOCKS_PER_SESSION) so an agent that cannot fix a
    finding is not blocked forever.
"""

import datetime
import hashlib
import json
import os
import subprocess
import sys
from typing import NoReturn

SEVERITIES = ["info", "low", "medium", "high", "critical"]

ZEROPATH_HOME = os.path.expanduser(os.environ.get("ZEROPATH_HOME", "~/.zeropath"))
CONFIG_PATH = os.path.join(ZEROPATH_HOME, "config.env")
CACHE_PATH = os.path.join(ZEROPATH_HOME, "cache", "hook-state.json")
LOG_DIR = os.path.join(ZEROPATH_HOME, "logs")

DEFAULTS = {
    "ZEROPATH_HOOKS_DISABLED": "false",
    "ZEROPATH_BLOCKING_STOP_HOOKS": "false",
    "ZEROPATH_HOOK_SEVERITY_THRESHOLD": "high",
    "ZEROPATH_HOOK_TIMEOUT_SECONDS": "240",
    "ZEROPATH_HOOK_MAX_BLOCKS_PER_SESSION": "3",
}


def load_config():
    """config.env values, overridden by real environment variables."""
    config = dict(DEFAULTS)
    if os.path.isfile(CONFIG_PATH):
        with open(CONFIG_PATH, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                config[key.strip()] = value.strip().strip('"').strip("'")
    for key in config:
        if key in os.environ:
            config[key] = os.environ[key]
    return config


def truthy(value):
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def emit(payload) -> NoReturn:
    if payload:
        print(json.dumps(payload))
    sys.exit(0)


def find_cli():
    override = os.environ.get("ZEROPATH_CLI")
    if override and os.access(override, os.X_OK):
        return override
    bundled = os.path.join(ZEROPATH_HOME, "bin", "zeropath")
    if os.access(bundled, os.X_OK):
        return bundled
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        candidate = os.path.join(directory, "zeropath")
        if os.access(candidate, os.X_OK):
            return candidate
    return None


def resolve_workspace(payload):
    for key in ("cwd", "workspace_root", "project_dir"):
        value = payload.get(key)
        if isinstance(value, str) and os.path.isdir(value):
            return value
    roots = payload.get("workspace_roots")
    if isinstance(roots, list):
        for root in roots:
            if isinstance(root, dict):
                root = root.get("path") or root.get("uri", "")
                root = root.removeprefix("file://")
            if isinstance(root, str) and os.path.isdir(root):
                return root
    return os.getcwd()


def run_git(workspace, args):
    result = subprocess.run(
        ["git", "-C", workspace, *args],
        capture_output=True,
        text=True,
        timeout=30,
    )
    return result.returncode, result.stdout


def read_working_tree_diff(workspace):
    """Staged + unstaged diff against HEAD; None when there is nothing to scan."""
    code, _ = run_git(workspace, ["rev-parse", "--is-inside-work-tree"])
    if code != 0:
        return None, False
    head_code, _ = run_git(workspace, ["rev-parse", "--verify", "HEAD"])
    has_head = head_code == 0
    diff_args = ["diff", "--no-ext-diff"] + (["HEAD"] if has_head else [])
    code, diff = run_git(workspace, diff_args)
    if code != 0 or not diff.strip():
        return None, has_head
    return diff, has_head


def load_state():
    try:
        with open(CACHE_PATH, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


def save_state(state):
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    with open(CACHE_PATH, "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=2)


def write_log(agent, report):
    os.makedirs(LOG_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(LOG_DIR, f"scan-{agent}-{stamp}.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)
    return path


def run_scan(cli, workspace, has_head, timeout_seconds):
    """Returns (vulnerabilities, error_message, raw_outcome)."""
    command = [cli, "scan-code", "--diff", "--caller", "agent", "--json",
               "--timeout", str(timeout_seconds)]
    if has_head:
        # Include staged changes by diffing against HEAD rather than the index.
        command[3:3] = ["--base-ref", "HEAD"]
    try:
        result = subprocess.run(
            command,
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=timeout_seconds + 60,
        )
    except subprocess.TimeoutExpired:
        return None, f"scan timed out after {timeout_seconds}s", None
    try:
        outcome = json.loads(result.stdout)
    except ValueError:
        detail = (result.stderr or result.stdout or "no output").strip()
        return None, detail.splitlines()[-1][:300], None
    final_status = (outcome.get("finalStatus") or {}).get("status")
    if final_status != "completed":
        error = (outcome.get("finalStatus") or {}).get("error") or f"job ended as {final_status}"
        return None, str(error)[:300], outcome
    vulnerabilities = ((outcome.get("results") or {}).get("result") or {}).get(
        "vulnerabilities"
    )
    return list(vulnerabilities or []), None, outcome


def severity_index(severity):
    try:
        return SEVERITIES.index(str(severity).lower())
    except ValueError:
        return SEVERITIES.index("high")  # unknown severities are treated as actionable


def summarize(vulnerabilities, limit=10):
    lines = []
    for vuln in vulnerabilities[:limit]:
        location = vuln.get("file", "unknown")
        if vuln.get("startLine"):
            location += f":{vuln['startLine']}"
        lines.append(f"- [{vuln.get('severity', '?')}] {vuln.get('title', 'finding')} ({location})")
    if len(vulnerabilities) > limit:
        lines.append(f"- ... and {len(vulnerabilities) - limit} more")
    return "\n".join(lines)


def severity_counts(vulnerabilities):
    counts = {}
    for vuln in vulnerabilities:
        sev = str(vuln.get("severity", "?")).lower()
        counts[sev] = counts.get(sev, 0) + 1
    ordered = [s for s in reversed(SEVERITIES) if s in counts]
    return ", ".join(f"{counts[s]} {s}" for s in ordered)


def main():
    agent = sys.argv[1] if len(sys.argv) > 1 else "claude-stop"
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        payload = {}

    config = load_config()
    if truthy(config["ZEROPATH_HOOKS_DISABLED"]):
        emit(None)

    workspace = resolve_workspace(payload)
    diff, has_head = read_working_tree_diff(workspace)
    if diff is None:
        emit(None)

    diff_hash = hashlib.sha256(diff.encode("utf-8", "replace")).hexdigest()
    state = load_state()
    workspace_state = state.get(workspace, {})

    blocking = truthy(config["ZEROPATH_BLOCKING_STOP_HOOKS"]) and agent == "claude-stop"
    threshold = config["ZEROPATH_HOOK_SEVERITY_THRESHOLD"].lower()
    if threshold not in SEVERITIES:
        threshold = "high"

    # A diff we already scanned and reported: don't pay scan latency again and
    # never re-block on it (the agent was already given the findings once).
    if workspace_state.get("diff_hash") == diff_hash:
        finding_count = workspace_state.get("finding_count", 0)
        if finding_count and agent == "claude-stop":
            emit({
                "systemMessage": (
                    f"ZeroPath: {finding_count} unresolved finding(s) in the working-tree "
                    f"diff (unchanged since the last scan). Report: {workspace_state.get('log_path', LOG_DIR)}"
                )
            })
        emit(None)

    cli = find_cli()
    if cli is None:
        emit({"systemMessage": "ZeroPath: `zeropath` CLI not found; skipping security scan. Re-run the agent_install installer."}
             if agent == "claude-stop" else None)

    timeout_seconds = int(config["ZEROPATH_HOOK_TIMEOUT_SECONDS"])
    scanned, error, outcome = run_scan(cli, workspace, has_head, timeout_seconds)
    vulnerabilities = scanned or []

    if error is not None:
        # Fail open: never hold the user's session hostage to scan availability.
        log_path = write_log(agent, {"workspace": workspace, "error": error, "outcome": outcome})
        emit({"systemMessage": f"ZeroPath: security scan did not complete ({error}). Log: {log_path}"}
             if agent == "claude-stop" else None)

    log_path = write_log(agent, {
        "workspace": workspace,
        "diffSha256": diff_hash,
        "outcome": outcome,
    })
    state[workspace] = {
        "diff_hash": diff_hash,
        "finding_count": len(vulnerabilities),
        "log_path": log_path,
    }

    if not vulnerabilities:
        save_state(state)
        emit(None)

    actionable = [v for v in vulnerabilities
                  if severity_index(v.get("severity")) >= SEVERITIES.index(threshold)]
    session_id = str(payload.get("session_id", "unknown"))
    sessions = state.setdefault("_sessions", {})
    blocks_used = sessions.get(session_id, 0)
    max_blocks = int(config["ZEROPATH_HOOK_MAX_BLOCKS_PER_SESSION"])

    if blocking and actionable and blocks_used < max_blocks:
        sessions[session_id] = blocks_used + 1
        # Forget the diff hash so the post-remediation rescan is not skipped.
        state[workspace]["diff_hash"] = None
        save_state(state)
        emit({
            "decision": "block",
            "reason": (
                f"ZeroPath scanned the uncommitted diff in {workspace} and found "
                f"{len(actionable)} security finding(s) at or above '{threshold}' severity:\n\n"
                f"{summarize(actionable)}\n\n"
                f"Remediate these findings now, then stop again so the diff is rescanned. "
                f"The full report (including suggested fixes) is at {log_path}. "
                f"If a finding is a false positive, explain why to the user instead of suppressing it."
            ),
        })

    save_state(state)
    if agent == "claude-stop":
        suffix = ""
        if actionable and not blocking:
            suffix = " Set ZEROPATH_BLOCKING_STOP_HOOKS=true in ~/.zeropath/config.env to make this blocking."
        elif actionable and blocks_used >= max_blocks:
            suffix = f" Block budget for this session ({max_blocks}) is exhausted; review manually."
        emit({
            "systemMessage": (
                f"ZeroPath: {len(vulnerabilities)} finding(s) in the working-tree diff "
                f"({severity_counts(vulnerabilities)}). Report: {log_path}.{suffix}"
            )
        })
    emit(None)


if __name__ == "__main__":
    main()
