"""Chargement de la configuration (config/*.toml) et des clés (.env)."""
import os
import tomllib
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[3]   # .../NEXORA


def _toml(name: str) -> dict:
    return tomllib.loads((ROOT / "config" / name).read_text(encoding="utf-8"))


def load_settings() -> dict:
    return _toml("settings.toml")


def load_models() -> dict:
    return _toml("models.toml")


def api_key(env_name: str) -> str | None:
    load_dotenv(ROOT / ".env")
    return os.environ.get(env_name) or None
