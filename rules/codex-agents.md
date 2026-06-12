# ZeroPath security scanning

This machine has ZeroPath integrated for point-of-generation security review.
Codex does not support lifecycle hooks, so scanning is your responsibility:

- After writing or modifying non-trivial code — and always before declaring a
  task complete — scan your changes. Preferred path: call the
  `asyncCodeScans.submit` tool on the `zeropath` MCP server with the
  working-tree diff (`input.kind: "diff"`) or the changed files
  (`input.kind: "files"`), a `target` of
  `{"kind": "auto", "remoteUrl": "<git remote url>"}`, and a short summary of
  the task and its security-relevant assumptions in `additionalContext`. Then
  poll `asyncCodeScans.status` and fetch `asyncCodeScans.results`.
  Shell alternative: `zeropath scan-code --diff --base-ref HEAD --caller agent --json`.
- Remediate `critical` and `high` findings before finishing; report `medium`
  and lower findings to the user with your assessment. If a finding is a false
  positive, say so with your reasoning instead of ignoring it silently.
- When the user asks about existing security issues in this organization, use
  the `zeropath` MCP tools (`issues.list`, `issues.get`, `scans.list`, ...)
  rather than guessing.
