# Architecture

```text
Grok Bot / MCP client
  │  local stdio JSON-RPC (initialize / tools/list / tools/call)
  ▼
lanes_gateway.mcp ── Content-Length or newline framing
  │
  ▼
exactly two tools ── lane_submit / lane_status
  │
  ▼
LaneService ── local checkout verify, cockpit path to wrapper,
               fixed argv, minimal env, timeout + kill/reap, redacted JSON
  │
  ▼
absolute planka-build ── open then worker, or show
```

The committed plugin files contain only a generic stdio command. Operator
paths, project aliases, and the two repo allowlists live in the process
environment or in an installed copy written by
`scripts/configure_plugin.py`.

`lane_submit` maps an allowlisted alias and repo id, verifies the local
checkout, preflights a durable state file, persists `opening` before the
first `planka-build open`, persists `opened` before `planka-build worker`,
and only replays a `completed` fingerprint as reused success. A retry of
an `opened` fingerprint resumes `worker` on the same card. An uncertain
`opening` fingerprint requires manual reconciliation and never issues a
second `open`. Worker argv never includes `--source`, `--request`, or
`--lane`. Codex remains the orchestrator.

`lane_status` calls only `planka-build show --card-id <validated>` and
returns card, status, judge, worker, lane, and QA after redaction.

Grok Bot requires a visible user-facing message before every tool call.
The skill keeps that visible line short.

## Deliberate limits

- two tools only; no generic command runner
- no Hermes agent, Hermes CLI, SSH, or client-supplied host path
- local stdio only; no HTTPS listener, OAuth, or public URL
- no deployment automation and no plugin activation
