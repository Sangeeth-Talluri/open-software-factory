# Security policy

## Reporting a vulnerability

Please report vulnerabilities **privately** through GitHub's
private vulnerability reporting for this repository:

**Security → Report a vulnerability** on
[github.com/Sangeeth-Talluri/open-software-factory](https://github.com/Sangeeth-Talluri/open-software-factory/security/advisories/new)

That opens a private security advisory visible only to you and the
maintainers. Please do not open a public issue for a vulnerability,
and do not disclose it publicly until a fix is available.

Include what you found, how to reproduce it, and what a successful
exploit could do. You can expect an acknowledgement within a few
days; this is a small project maintained in spare time, so fixes
are best-effort — reports are still genuinely welcome.

## Scope notes

A few design properties are worth knowing before you report:

- **The board is local-only by design.** `osf board` binds
  127.0.0.1 and has no authentication. Exposing it beyond localhost
  (port forwarding, a reverse proxy) is operator error, not a
  supported configuration — but if you find a way for the board to
  write anything other than a decision row, that *is* in scope.
- **The factory executes commands from your own config and specs**
  (acceptance checks, harness CLIs, notify hooks). That is the
  product working as intended for the operator who wrote them.
  In scope: a *spec or config supplied by someone else* escaping
  the documented behavior (e.g. argv-only execution being bypassed
  into shell interpretation).
- **API keys** are read from environment variables named in your
  config and are never written to the state DB or reports. A code
  path that logs or persists a key value is in scope.

## Supported versions

Only the latest release is supported with security fixes.
