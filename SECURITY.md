# Security Policy

APEX is a paper-trading-only research platform. Live trading is disabled
by design, and no broker execution path exists. That boundary is a safety
property of the project, not a configuration suggestion.

## Reporting a vulnerability

Please report security issues privately through GitHub Security Advisories
("Report a vulnerability" under the repository's Security tab) rather than
opening a public issue. Include a description, affected version/commit,
and a reproduction if possible.

## Scope notes

Known open items are tracked honestly in `KNOWN_ISSUES.md` and
`AUDIT_FINDINGS.md`, including:

- The local API is not yet read-only in effect (a GET can create registry
  state) and `--host` is unrestricted with no authentication or origin
  checks. **Do not expose the API beyond loopback.**
- Registry identities are attested strings, not authenticated humans.
  Separation of duties enforces distinct strings, not distinct people.
- Evidence bundles are internally consistent, not authenticated. Resume
  verification establishes consistency, not provenance.

Do not run APEX with real credentials. Configuration loading rejects
credential-like keys, and no code path requires or accepts exchange
secrets.
