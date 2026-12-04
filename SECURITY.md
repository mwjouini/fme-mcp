# Security Policy

## Supported Versions

We provide security patches and vulnerability remediations for the following releases:

| Version | Supported |
| :--- | :--- |
| **1.1.x** | :white_check_mark: Active security support |
| **1.0.x** | :white_check_mark: Supported |
| < 1.0.0 | :x: Unsupported |

---

## Reporting a Vulnerability

**Please do not report security vulnerabilities through public GitHub issues.**

If you discover a security vulnerability in `fme-mcp`, please report it privately via GitHub Private Vulnerability Reporting or by emailing the project maintainer:

- **Security Contact**: Mohamed Wael JOUINI (`mohamed.wael.jouini@gmail.com`)
- **PGP Key**: Available on request.

Please include:
1. A description of the vulnerability, potential impact, and affected components.
2. Step-by-step reproduction instructions or a minimal Proof of Concept (PoC).
3. Any suggested remediations or mitigations.

### Response Timelines
- **Acknowledgement**: Within 48 hours.
- **Triage & Assessment**: Within 5 working days.
- **Fix & Advisory Release**: Coordinated with the reporter, typically within 30 days.

---

## Security & Privacy Architecture Highlights

`fme-mcp` implements layered security controls (see [docs/security.md](docs/security.md) and [PRIVACY.md](PRIVACY.md)):

- **Authentication & RBAC (`RBACEngine`)**: HTTP/SSE deployments support static API-key authentication (`FME_MCP_AUTH_MODE=api_key`, `FME_MCP_API_KEY`) using constant-time digest comparison, and every MCP tool call is checked against `RBACEngine` role permissions (`FME_MCP_DEFAULT_ROLE`). OAuth 2.1 / OIDC JWT validation should be terminated at an external reverse proxy until native OIDC validation lands on the roadmap.
- **PathGuard**: Strict canonical path resolution (`Path.resolve()`), symlink/junction escape checks, Windows device name / NTFS ADS rejection, and containment within `FME_MCP_ALLOWED_DIRS`.
- **CommandGuard**: Zero shell invocations (`shell=False`), binary allowlisting (`fme`, `fme.exe`, `python*`), argument/directive validation, and sanitized environment forwarding. Arbitrary Python execution (`fme_execute_python`) is disabled by default (`FME_MCP_ALLOW_PYTHON_EXECUTION=false`).
- **SSRFGuard**: Pre-DNS IP validation blocking loopback, private RFC1918, CGNAT, link-local/metadata, unspecified, and IPv4-mapped IPv6 addresses, plus `FME_MCP_ALLOWED_OUTBOUND_DOMAINS` allowlist enforcement.
- **RedactionEngine**: Automatic scrubbing of secrets, tokens, private keys, and personal data across tool responses, structured JSON logs, error payloads, and audit events.
- **AuditLogger**: Thread-safe, SHA-256 (or HMAC-SHA256 via `FME_MCP_ENCRYPTION_KEY`) hash-chained audit trail with optional JSONL persistence (`FME_MCP_AUDIT_LOG_PATH`) and GDPR Art. 15/17 export & erasure tools.
