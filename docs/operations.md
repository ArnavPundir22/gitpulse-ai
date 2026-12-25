# Operations Quick Reference

For complete documentation, see the **[Documentation Hub](index.md)** and **[Usage, Deployment & API Guide](usage-and-deployment.md)**.

## Configuration
Settings are loaded from [`configs/default.toml`](../configs/default.toml) and overridden by `.env` or environment variables:
- `GEMINI_API_KEY`: Optional Google Gemini API key.
- `GEMINI_MODEL`: Default `gemini-2.5-flash`.
- `OLLAMA_URL` / `OLLAMA_MODEL`: Optional local Ollama fallback (`http://127.0.0.1:11434/api/generate`, `llama3.2:3b`).
- `GITPULSE_HOST` / `GITPULSE_PORT`: Local HTTP bind address (`127.0.0.1:8765`).
- `GITPULSE_REPO`: Default repository path used by the web console (`cwd` by default).

## CLI Commands
Run via `gitpulse <command>` (after `make install`) or `PYTHONPATH=src python3 -m gitpulse <command>`:
- `analyze --repo . [--base main] [--post-pr] [--offline] [--report-out .gitpulse-report.json]`
- `digest --repo . [--since "24 hours ago"] [--offline] [--post-issue] [--out ACHIEVEMENTS.md]`
- `install-hook /path/to/repo [--force]`
- `pre-commit --repo /path/to/repo`
- `serve [--host 127.0.0.1] [--port 8765] [--repo /path/to/repo]`
- `sandbox --scenario clean|secret|syntax|failing_test`
