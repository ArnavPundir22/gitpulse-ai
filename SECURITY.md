# Security Policy

## Secret Handling Guarantees
- All incoming diffs and changed file contents are scanned locally via regex and Shannon entropy (`>= 3.7` bits/char) before any external HTTP request is constructed.
- Detected credentials, URL passwords, and PEM private key blocks are replaced with `[REDACTED_SECRET]` inside `masked_diff`.
- API keys (`GEMINI_API_KEY`, `GITHUB_TOKEN`) are read exclusively from environment variables or `.env` (`chmod 600`, gitignored) and never logged or serialized into HTTP payloads or PR reports.
- Repository paths are canonicalized and checked against the repository root to prevent path traversal and symlink escape.

## Reporting a Vulnerability
Please open a private security advisory or contact `arnavp128@gmail.com` directly with reproduction details.
