# Security Policy

## Supported version

Security fixes target the latest copy of this standalone plugin folder.

## Safe operation

- Run the server only as a local stdio child of Grok Bot or another
  trusted MCP client. Do not expose it as a network service.
- Never commit operator environment, installed `mcp.json` copies, or the
  lanes state file.
- Protect the environment file and lanes state file with mode 0600. The
  state file must be an absolute, non-symlinked path.
- Keep two allowlists: `GROKBOT_LANES_LOCAL_REPOS` for the checkout the
  Mac plugin can verify, and `GROKBOT_LANES_COCKPIT_REPOS` for the path
  sent to `planka-build --repo`. Repo ids must match.
- Point `GROKBOT_LANES_PLANKA_BUILD` at an absolute executable named
  `planka-build` only. Do not pass a client-supplied binary, path, or
  command.
- Treat wrapper output as untrusted. The server returns redacted fields
  only and never echoes raw stdout.
- Persist `opening` before the first wrapper `open`. An uncertain
  `opening` fingerprint requires manual reconciliation and never issues
  a second `open`.
- Use `scripts/configure_plugin.py --install-root` so operator values land
  only in an installed copy. The script refuses secrets, OAuth, domains,
  DNS, and public URLs.

## Known limitations

This plugin is local-process only. The host that spawns the stdio server
must already be trusted. There is no network authentication layer.

This plugin is not activated or published by the repository. The operator
decides whether to run it.

## Reporting a vulnerability

Open a GitHub security advisory on the parent repository. Do not include
live tokens, environment dumps, private hostnames, or conversation
content in a public issue.
