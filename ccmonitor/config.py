"""Optional machine-local defaults for the scan and dashboard commands."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

BACKENDS = ("heuristic", "claude-cli", "bedrock")


@dataclass(frozen=True)
class Config:
    classifier: str = "heuristic"
    classifier_model: str | None = None
    pricing: Path | None = None


def user_config_path() -> Path:
    if os.name == "nt":
        root = os.environ.get("APPDATA")
        fallback = Path.home() / "AppData" / "Roaming"
    else:
        root = os.environ.get("XDG_CONFIG_HOME")
        fallback = Path.home() / ".config"
    base = Path(root) if root and Path(root).is_absolute() else fallback
    return base / "ccmonitor" / "config.toml"


def add_config_options(parser):
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--config", type=Path, help="read user defaults from this TOML file")
    options.add_argument("--no-config", action="store_true", help="ignore the per-user configuration")


def load_config(path: Path | None, disabled: bool) -> Config:
    if disabled:
        return Config()
    source = path if path is not None else user_config_path()
    try:
        source = source.expanduser()
        with source.open("rb") as f:
            data = tomllib.load(f)
    except FileNotFoundError:
        if path is None:
            return Config()
        raise ValueError(f"Config file not found: {source}") from None
    except (OSError, ValueError, RuntimeError) as exc:
        raise ValueError(f"Cannot read config {source}: {exc}") from exc

    for key, value in data.items():
        if key not in {"classifier", "classifier_model", "pricing"}:
            raise ValueError(f"{source}: unknown config key {key!r}")
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{source}: {key} must be a nonempty string")
    backend = data.get("classifier", "heuristic")
    if backend not in BACKENDS:
        raise ValueError(f"{source}: classifier must be one of {', '.join(BACKENDS)}")
    model = data.get("classifier_model")
    if model and backend == "heuristic":
        raise ValueError(f"{source}: classifier_model requires classifier = 'bedrock' or 'claude-cli'")
    pricing = None
    if "pricing" in data:
        try:
            pricing = source.parent / Path(data["pricing"]).expanduser()
        except RuntimeError as exc:
            raise ValueError(f"{source}: cannot expand the user directory in pricing") from exc
    return Config(backend, model, pricing)
