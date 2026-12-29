"""Model-ID normalisation (incl. Bedrock IDs) and per-call cost."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PRICING = Path(__file__).resolve().parent / "assets" / "pricing.json"

# Bedrock cross-region inference-profile prefixes. "global." is the global endpoint;
# the rest are geographic (regional) profiles.
_GLOBAL_PREFIXES = ("global.",)
_REGIONAL_PREFIXES = ("us.", "eu.", "apac.", "jp.", "au.", "ca.", "us-gov.")


@dataclass(frozen=True)
class ModelId:
    raw: str
    canonical: str  # e.g. claude-opus-5-5
    endpoint: str  # "global" | "regional" | "none"


def normalize_model(raw: str | None) -> ModelId:
    """Map first-party, Bedrock and Vertex model strings to one canonical id.

    Handles: ``claude-opus-5-5``, ``anthropic.claude-opus-5-5``,
    ``us.anthropic.claude-sonnet-4-5-20250929-v1:0``,
    ``global.anthropic.claude-fable-5-2``, ``claude-opus-4-5@20251101``,
    ``claude-opus-5-5[1m]`` and inference-profile ARNs ending in one of those.
    Application inference profiles (opaque ARNs) cannot be resolved and come
    back unchanged.
    """
    s = (raw or "").strip()
    if not s:
        return ModelId(raw or "", "unknown", "none")
    endpoint = "regional" if s.startswith("arn:aws-us-gov:") else "none"
    if s.startswith("arn:"):
        s = s.rsplit("/", 1)[-1]
    s = s.lower()
    for p in _GLOBAL_PREFIXES:
        if s.startswith(p):
            s, endpoint = s[len(p):], "global"
    for p in _REGIONAL_PREFIXES:
        if s.startswith(p):
            s, endpoint = s[len(p):], "regional"
    if s.startswith("anthropic."):
        s = s[len("anthropic."):]
    s = re.sub(r"\[[^\]]*\]$", "", s)  # [1m]
    s = re.sub(r"-v\d+(:\d+)?$", "", s)  # Bedrock -v1:0
    s = re.sub(r"[@-]\d{8}$", "", s)  # dated snapshot
    return ModelId(raw or "", s, endpoint)


@dataclass
class Usage:
    input: int = 0
    cache_write_5m: int = 0
    cache_write_1h: int = 0
    cache_read: int = 0
    output: int = 0

    @property
    def cache_write(self) -> int:
        return self.cache_write_5m + self.cache_write_1h

    @property
    def context(self) -> int:
        """Total prompt size the model saw on this call."""
        return self.input + self.cache_write + self.cache_read


def _numbers(row: dict, keys, location: str) -> dict:
    if not isinstance(row, dict):
        raise ValueError(f"{location} must be an object")
    values = {}
    for key in keys:
        value = row.get(key)
        if type(value) not in (int, float) or value < 0 or not math.isfinite(value):
            raise ValueError(f"{location}.{key} must be a finite, nonnegative number")
        values[key] = value
    return values


class PriceBook:
    def __init__(self, path: Path | str | dict = DEFAULT_PRICING):
        origin = "saved price table" if isinstance(path, dict) else str(path)
        try:
            data = path if isinstance(path, dict) else json.loads(Path(path).read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("models"), dict):
                raise ValueError("models must be an object")
            self.defaults = _numbers(data.get("defaults"),
                                     ("cache_write_5m_multiplier", "cache_write_1h_multiplier",
                                      "cache_read_multiplier"), "defaults")
            endpoints = data.get("endpoint_multiplier", {})
            if not isinstance(endpoints, dict):
                raise ValueError("endpoint_multiplier must be an object")
            self.endpoint_mult = _numbers(endpoints, (k for k in endpoints if not k.startswith("_")),
                                          "endpoint_multiplier")
            self.models = {}
            for name, row in data["models"].items():
                if name.startswith("_"):
                    continue
                location = f"models.{name}"
                rates = _numbers(row, ("input", "output"), location)
                rates.update(_numbers(row, (k for k in ("cache_write_5m", "cache_write_1h", "cache_read")
                                            if k in row), location))
                if row.get("long_context") is not None:
                    rates["long_context"] = _numbers(row["long_context"], ("threshold_tokens", "input", "output"),
                                                     f"{location}.long_context")
                self.models[name] = rates
        except (ValueError, OverflowError) as exc:
            raise ValueError(f"Invalid pricing in {origin}: {exc}") from exc

    def table(self) -> dict:
        """Only the fields used for pricing, suitable for saving with a private report."""
        return {"defaults": self.defaults, "endpoint_multiplier": self.endpoint_mult, "models": self.models}

    def rates(self, model: str, context_tokens: int = 0) -> dict | None:
        """Per-MTok rates for a canonical model id, or None if unpriced."""
        m = self.models.get(model)
        if m is None:
            return None
        inp, out = m["input"], m["output"]
        lc = m.get("long_context")
        if lc and context_tokens > lc["threshold_tokens"]:
            inp, out = lc["input"], lc["output"]
        d = self.defaults
        return {
            "input": inp,
            "output": out,
            "cache_write_5m": m.get("cache_write_5m", inp * d["cache_write_5m_multiplier"]),
            "cache_write_1h": m.get("cache_write_1h", inp * d["cache_write_1h_multiplier"]),
            "cache_read": m.get("cache_read", inp * d["cache_read_multiplier"]),
        }

    def _multiplier(self, mid: ModelId, speed: str) -> tuple[float | None, str]:
        if speed == "fast":
            # Speed is observable, but the provider and its fast rate aren't.
            return None, "fast rate unavailable"
        premium = self.endpoint_mult.get("regional_claude_4_5_plus")
        # A saved or negotiated 'regional' multiplier always takes precedence.
        if mid.endpoint != "regional" or "regional" in self.endpoint_mult or premium is None:
            return self.endpoint_mult.get(mid.endpoint, 1.0), ""
        raw = mid.raw.strip().lower()
        if raw.startswith("arn:aws-us-gov:") or raw.rsplit("/", 1)[-1].startswith("us-gov."):
            return None, "GovCloud rate unavailable"
        version = re.fullmatch(r"claude-[a-z]+-(\d{1,3})(?:-(\d{1,3}))?", mid.canonical)
        if not version or (int(version[1]), int(version[2] or 0)) < (4, 5):
            return None, "regional rate unavailable"
        return premium, ""

    def unpriced_label(self, mid: ModelId, *, speed: str = "") -> str:
        """Identify exclusions by canonical model and, if applicable, rate type."""
        _, reason = self._multiplier(mid, speed)
        return f"{mid.canonical} ({reason})" if reason else mid.canonical

    def cost(self, mid: ModelId, u: Usage, *, speed: str = "") -> dict | None:
        """Dollar cost split by token type, or None if the applicable rate is unknown."""
        r = self.rates(mid.canonical, u.context)
        if r is None:
            return None
        multiplier, _ = self._multiplier(mid, speed)
        if multiplier is None:
            return None
        k = multiplier / 1_000_000
        parts = {
            "input": u.input * r["input"] * k,
            "cache_write_5m": u.cache_write_5m * r["cache_write_5m"] * k,
            "cache_write_1h": u.cache_write_1h * r["cache_write_1h"] * k,
            "cache_read": u.cache_read * r["cache_read"] * k,
            "output": u.output * r["output"] * k,
        }
        parts["total"] = sum(parts.values())
        return parts
