"""
MarketWatcher — threshold configuration loader.

thresholds.yaml is the single source of truth for all signal thresholds.
Scorers call _t(metric, key, default) which returns the yaml value when present,
falling back to the hardcoded default so the system works without the yaml file.

Usage in scorers:
    from config import _t
    if v > _t("move", "red_above", 130): ...
"""
from __future__ import annotations
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).parent
_YAML_PATH = _ROOT / "thresholds.yaml"

THRESHOLDS: dict = {}

def _load_yaml() -> dict:
    if not _YAML_PATH.exists():
        return {}
    try:
        import yaml
        raw = yaml.safe_load(_YAML_PATH.read_text(encoding="utf-8"))
        return raw or {}
    except Exception:
        return {}

THRESHOLDS = _load_yaml()

def _t(metric: str, key: str, default: Any) -> Any:
    """Look up a threshold from thresholds.yaml; fall back to default if missing."""
    return THRESHOLDS.get(metric, {}).get(key, default)

def reload() -> None:
    """Hot-reload thresholds from disk (useful for live recalibration)."""
    global THRESHOLDS
    THRESHOLDS = _load_yaml()
