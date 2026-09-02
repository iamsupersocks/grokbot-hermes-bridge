# GrokBot Vikunja Lanes

A standalone MCP gateway and Agent Plugin that lets Grok Bot submit and
inspect operator-owned Vikunja lanes. Grok Bot remains the chat window.
The operator-configured `planka-build` binary is the only backend.

This folder is autonomous. It does not activate or modify the sibling
Hermes bridge plugin. The repository copy contains no live endpoint,
token, hostname, private address, user path, account handle, or
conversation.

## How it works

1. The gateway exposes exactly two MCP tools: `lane_submit` and
   `lane_status`.
2. An HTTPS reverse proxy or tunnel makes `/mcp` reachable from Grok Bot.
3. Grok Bot discovers the gateway's OAuth flow. You approve the
   connection in a browser with a private owner code stored only in the
   server environment.
4. `lane_submit` maps `project_alias` and `repo_id` through operator
   environment, requires a durable safe state file, then calls only the
   absolute `planka-build` binary with fixed argv `open` then `worker`.
5. `lane_status` calls only `planka-build show` with a validated card id
   and returns redacted card, status, judge, worker, lane, and QA.

There is no SSH endpoint, generic shell tool, Hermes agent, Hermes CLI,
environment dump, or committed credential. The owner code is not accepted
as an MCP bearer token.

## Tools

`lane_submit(project_alias, repo_id, objective, acceptance_criteria)`

- Alias and repo id are allowlisted in operator environment. A free
  project title or filesystem path from the client is refused.
- Affirmative `push`, `merge`, `deploy`, or `publish` demands are
  refused. Direct negative guardrails such as "no push, merge or deploy"
  stay allowed.
- No client lane override is accepted. Worker argv never includes
  `--source`, `--request`, or `--lane`. Codex remains the orchestrator.
- Submit persists `opening` before the first `open`. A retry of that
  uncertain fingerprint returns `needs_reconciliation` and never issues
  a second `open`.
- `open` persists `opened` before `worker` starts. A retry of that
  fingerprint resumes `worker` on the same card. Only a `completed`
  fingerprint is returned as reused success.

`lane_status(card_id)`

- The card id is validated before any wrapper call.
- The tool never returns raw wrapper output.

## Requirements

- Python 3.11+
- An operator-installed `planka-build` binary at an absolute path
- A public HTTPS hostname or tunnel that forwards to `127.0.0.1:8100`
- Grok Bot, Codex, or another Streamable HTTP MCP client with OAuth

## 1. Run the gateway

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
cp examples/env.example .env.local
```

Fill `.env.local` locally, protect it, then load it into the process.
Never commit it. At minimum set a strong owner code, a public HTTPS
base URL, the absolute `planka-build` path, project and repo maps, and
an absolute state file.

Start the local-only service:

```bash
python -m lanes_gateway.mcp --host 127.0.0.1 --port 8100
```

`GET /health` should return `{"status":"ok"}`. Put HTTPS in front of the
service; do not expose port 8100 directly.

## 2. Configure the plugin

```bash
python scripts/configure_plugin.py https://mcp.example.com/mcp
```

The generated config contains only the URL. Do **not** add an
`Authorization` header. Grok Bot uses OAuth discovery and PKCE.

This plugin is not published or activated by this repository. The
operator decides whether to install the folder.

## Grok Bot's visible-message limitation

Grok Bot currently emits a short visible message before every tool call.
The plugin cannot hide or remove that host-level step. The bundled skill
keeps it brief and prevents Grok Bot from inventing a lanes result.

## Security model

- Fail-closed secret and HTTPS issuer URL
- Absolute `planka-build` basename only, fixed argv, no `shell=True`
- Mandatory non-symlinked state file before any submit
- Redacted, size-capped JSON only
- No Hermes agent import, Hermes CLI, SSH, or client-supplied command

See `ARCHITECTURE.md` and `SECURITY.md`.
