# ZeroPath security scanning

This machine has ZeroPath integrated for point-of-generation security review.

- After writing or modifying non-trivial code, scan it before you consider the
  task done. Preferred path: call the `asyncCodeScans.submit` tool on the
  `zeropath` MCP server with the working-tree diff (`input.kind: "diff"`) or
  the changed files (`input.kind: "files"`), a `target` of
  `{"kind": "auto", "remoteUrl": "<git remote url>"}`, and a short summary of
  the task and its security-relevant assumptions in `additionalContext`. Then
  poll `asyncCodeScans.status` and fetch `asyncCodeScans.results`.
  Shell alternative: `zeropath scan-code --diff --base-ref HEAD --caller agent --json`.
- Remediate `critical` and `high` findings before finishing; report `medium`
  and lower findings to the user with your assessment.
- When the user asks about existing security issues in this organization, use
  the `zeropath` MCP tools (`issues.list`, `issues.get`, `scans.list`, ...)
  rather than guessing.
- A ZeroPath Stop hook may scan your uncommitted diff when you end a turn. If
  it blocks you with findings, fix the real ones; if a finding is a false
  positive, say so to the user with your reasoning instead of suppressing it.
