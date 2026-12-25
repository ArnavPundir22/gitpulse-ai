"""Declarative TOML and environment configuration loader."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 compatibility
    tomllib = None  # type: ignore[assignment]

_DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "configs" / "default.toml"


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8765
    max_diff_bytes: int = 24000
    secret_entropy_threshold: float = 3.7
    secret_min_len: int = 20
    test_timeout_sec: int = 30
    gemini_model: str = "gemini-2.5-flash"
    ollama_url: str = "http://127.0.0.1:11434/api/generate"
    ollama_model: str = "llama3.2:3b"


def load_settings(config_path: Path | None = None) -> Settings:
    """Load settings from configs/default.toml (if present) and apply environment overrides."""
    raw: dict = {}
    path = Path(config_path) if config_path else (
        Path(os.environ["GITPULSE_CONFIG"])
        if os.environ.get("GITPULSE_CONFIG")
        else _DEFAULT_CONFIG_PATH
    )
    if tomllib is not None and path.is_file():
        try:
            raw = tomllib.loads(path.read_text(encoding="utf-8"))
        except OSError:
            raw = {}

    srv = raw.get("server") or {}
    git_cfg = raw.get("git") or {}
    chk = raw.get("checks") or {}
    prov = raw.get("providers") or {}

    return Settings(
        host=os.environ.get("GITPULSE_HOST", str(srv.get("host", "127.0.0.1"))).strip() or "127.0.0.1",
        port=int(os.environ.get("GITPULSE_PORT", str(srv.get("port", 8765))).strip() or 8765),
        max_diff_bytes=int(git_cfg.get("max_diff_bytes", 24000)),
        secret_entropy_threshold=float(chk.get("secret_entropy_threshold", 3.7)),
        secret_min_len=int(chk.get("secret_min_len", 20)),
        test_timeout_sec=int(chk.get("test_timeout_sec", 30)),
        gemini_model=os.environ.get("GEMINI_MODEL", str(prov.get("gemini_model", "gemini-2.5-flash"))).strip() or "gemini-2.5-flash",
        ollama_url=os.environ.get("OLLAMA_URL", str(prov.get("ollama_url", "http://127.0.0.1:11434/api/generate"))).strip() or "http://127.0.0.1:11434/api/generate",
        ollama_model=os.environ.get("OLLAMA_MODEL", str(prov.get("ollama_model", "llama3.2:3b"))).strip() or "llama3.2:3b",
    )
