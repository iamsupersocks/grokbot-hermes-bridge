# Architecture

```text
Grok Bot / MCP client
  │  HTTPS + OAuth 2.1 discovery, DCR and PKCE
  ▼
reverse proxy or tunnel
  │  forwards to localhost only
  ▼
HardeningMiddleware ── health, host/origin, auth, size, rate, concurrency
  │
  ▼
FastMCP Streamable HTTP ── lane_submit / lane_status only
  │
  ▼
LaneService ── fixed argv, minimal env, timeout + kill/reap, redacted JSON
  │
  ▼
absolute planka-build ── open then worker, or show
```

The plugin files contain only the public MCP URL and skill instructions.
OAuth client registrations are created by the client and stored on the
server. Owner code, repo paths, and the wrapper path live only in the
gateway process environment.

`lane_submit` maps an allowlisted alias and repo id, preflights a durable
state file, persists `opening` before the first `planka-build open`,
persists `opened` before `planka-build worker`, and only replays a
`completed` fingerprint as reused success. A retry of an `opened`
fingerprint resumes `worker` on the same card. An uncertain `opening`
fingerprint requires manual reconciliation and never issues a second
`open`. Worker argv never includes `--source`, `--request`, or `--lane`.
Codex remains the orchestrator.

`lane_status` calls only `planka-build show --card-id <validated>` and
returns card, status, judge, worker, lane, and QA after redaction.

Grok Bot requires a visible user-facing message before every tool call.
The skill keeps that visible line short.

## Deliberate limits

- two tools only; no generic command runner
- no Hermes agent, Hermes CLI, SSH, or client-supplied host path
- single-owner authorization model
- localhost bind; TLS is terminated outside Python
- no deployment automation and no plugin activation
