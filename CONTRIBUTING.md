# Contributing to GitPulse

1. Fork the repository and create a topic branch from `main`.
2. Keep runtime dependencies strictly within the Python 3.10+ standard library.
3. Add or update unit and integration tests under `tests/unit/` and `tests/integration/`.
4. Verify locally before opening a Pull Request:
   ```bash
   ./scripts/verify.sh
   ```
5. Ensure no secrets, `.env` files, or `.sandbox/` directories are included in commits.
