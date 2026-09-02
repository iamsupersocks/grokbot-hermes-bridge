# Security Policy

## Supported version

Security fixes target the latest copy of this standalone plugin folder.

## Safe operation

- Keep the gateway bound to `127.0.0.1` and terminate TLS at a trusted
  reverse proxy or tunnel.
- Use a unique random `GROKBOT_LANES_SECRET` of at least 32 characters.
  Rotate it if it was ever pasted into chat, committed, or logged.
- Never add an `Authorization` header to the plugin MCP config. Let the
  client complete OAuth discovery and PKCE.
- Protect the environment file, OAuth client store, and lanes state file
  with mode 0600. The state file must be an absolute, non-symlinked path.
- Keep `GROKBOT_LANES_ALLOWED_HOSTS` narrow.
- Point `GROKBOT_LANES_PLANKA_BUILD` at an absolute executable named
  `planka-build` only. Do not pass a client-supplied binary, path, or
  command.
- Treat wrapper output as untrusted. The gateway returns redacted fields
  only and never echoes raw stdout.
- Persist `opening` before the first wrapper `open`. An uncertain
  `opening` fingerprint requires manual reconciliation and never issues
  a second `open`.

## Known limitations

The bundled OAuth provider is for a single trusted owner. Refresh tokens
are signed and expire, but there is no per-token revocation database.
Rotate the owner secret to invalidate every issued token.

This plugin is not activated or published by the repository. The operator
decides whether to run it.

## Reporting a vulnerability

Open a GitHub security advisory on the parent repository. Do not include
live tokens, environment dumps, private hostnames, or conversation
content in a public issue.
