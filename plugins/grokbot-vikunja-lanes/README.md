# GrokBot Vikunja Lanes

A standalone local MCP server and Agent Plugin that lets Grok Bot submit
and inspect operator-owned Vikunja lanes. Grok Bot remains the chat
window. The operator-configured `planka-build` binary is the only
backend.

This folder is autonomous. It does not activate or modify the sibling
Hermes bridge plugin. The repository copy contains no live endpoint,
token, hostname, private address, user path, account handle, or
conversation.

## How it works

1. Grok Bot starts `python3 -m lanes_gateway.mcp` as a local stdio MCP
   server. The committed manifests are generic and contain no operator
   paths.
2. The server speaks JSON-RPC MCP (`initialize`, `tools/list`,
   `tools/call`) with newline or `Content-Length` framing. It exposes
   exactly two tools: `lane_submit` and `lane_status`.
3. `lane_submit` maps `project_alias` and `repo_id` through operator
   environment, verifies the local checkout allowlist, transmits only the
   cockpit path to the wrapper, requires a durable safe state file, then
   calls only the absolute `planka-build` binary with fixed argv `open`
   then `worker`.
4. `lane_status` calls only `planka-build show` with a validated card id
   and returns redacted card, status, judge, worker, lane, and QA.

There is no HTTPS listener, OAuth flow, SSH endpoint, generic shell
tool, Hermes agent, Hermes CLI, environment dump, or committed
credential.

## Tools

`lane_submit(project_alias, repo_id, objective, acceptance_criteria)`

- Alias and repo id are allowlisted in operator environment. A free
  project title or filesystem path from the client is refused.
- The plugin validates a local checkout path, then sends the separate
  cockpit path to `planka-build --repo`.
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
- A local git checkout for each allowlisted `repo_id`
- Grok Bot, Codex, or another local stdio MCP client

## 1. Prepare operator environment

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
cp examples/env.example .env.local
```

Fill `.env.local` locally, protect it, then load it into the process
that Grok Bot will spawn. Never commit it. Set the absolute
`planka-build` path, project aliases, the local-verify repo map, the
cockpit repo map, and an absolute state file.

The committed `mcp.json` and `.mcp.json` stay generic stdio templates.

## 2. Configure an installed copy

Inject operator values only into a copy, never into the source tree:

```bash
python scripts/configure_plugin.py \
  --install-root /absolute/path/to/installed-copy \
  --planka-build /absolute/path/to/planka-build \
  --projects labx \
  --local-repos example-repo=/absolute/path/to/local-checkout \
  --cockpit-repos example-repo=/absolute/path/to/cockpit-repo \
  --state-file /protected/path/lanes-state.json
```

The script writes stdio `command` / `args` / `env` into that copy. It
refuses secrets, OAuth, domains, DNS, and public URLs.

This plugin is not published or activated by this repository. The
operator decides whether to install the folder.

## Grok Bot's visible-message limitation

Grok Bot currently emits a short visible message before every tool call.
The plugin cannot hide or remove that host-level step. The bundled skill
keeps it brief and prevents Grok Bot from inventing a lanes result.

## Security model

- Local stdio only; no public service, secret, or OAuth issuer
- Separate local-verify and cockpit repo allowlists
- Absolute `planka-build` basename only, fixed argv, no `shell=True`
- Mandatory non-symlinked state file before any submit
- Redacted, size-capped JSON only
- No Hermes agent import, Hermes CLI, SSH, or client-supplied command

See `ARCHITECTURE.md` and `SECURITY.md`.
