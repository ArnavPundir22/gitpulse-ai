"""GitPulse — automated pre-commit quality gate, static/secret analyzer, and commit summarizer."""

from __future__ import annotations

import os
from pathlib import Path

__version__ = "1.0.0"


def load_dotenv(env_path: Path | None = None) -> None:
    """Load KEY=VALUE pairs from .env into os.environ without overwriting existing keys."""
    candidates = (
        [Path(env_path)]
        if env_path is not None
        else [
            Path.cwd() / ".env",
            Path(__file__).resolve().parents[2] / ".env",
        ]
    )
    target = next((p for p in candidates if p.is_file()), None)
    if target is None:
        return

    for raw_line in target.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if not key:
            continue
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        os.environ.setdefault(key, val)
