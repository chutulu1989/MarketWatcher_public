"""
MarketWatcher — threshold configuration loader.

thresholds.yaml is the single source of truth for all signal thresholds.
Scorers call _t(metric, key, default) which returns the yaml value when present,
falling back to the hardcoded default so the system works without the yaml file.

Regime-conditioned thresholds:
    ACTIVE_REGIME is set to "high_rate" by market_dashboard._run() when the
    latest 3m10y spread is negative (inverted curve = tight policy environment).
    _t_reg() checks _regimes.<metric>.<regime>.<key> before falling back to the
    normal flat threshold, allowing different alert levels per macro regime.

Usage in scorers:
    from thresholds import _t, _t_reg
    if v > _t("move", "red_above", 130): ...          # regime-insensitive
    if v > _t_reg("nfci", "red_above", 0.5): ...      # regime-aware
"""
from __future__ import annotations
from pathlib import Path
from typing import Any, Optional

_ROOT = Path(__file__).parent
_YAML_PATH = _ROOT / "thresholds.yaml"

THRESHOLDS: dict = {}
ACTIVE_REGIME: str = "normal"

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

def _t_reg(metric: str, key: str, default: Any) -> Any:
    """Regime-conditioned threshold lookup.

    If ACTIVE_REGIME != 'normal', first checks _regimes.<metric>.<regime>.<key>
    in thresholds.yaml before falling back to the flat normal threshold.
    """
    if ACTIVE_REGIME != "normal":
        override = (
            THRESHOLDS.get("_regimes", {})
            .get(metric, {})
            .get(ACTIVE_REGIME, {})
            .get(key)
        )
        if override is not None:
            return override
    return _t(metric, key, default)

def set_regime(s3m10y_bps: Optional[float]) -> None:
    """Set the active scoring regime based on the 3m10y spread.

    Negative 3m10y (inverted curve) = high_rate regime.
    Called by market_dashboard._run() immediately after the parallel fetch
    so that all downstream scorers use regime-appropriate thresholds.
    """
    global ACTIVE_REGIME
    if isinstance(s3m10y_bps, (int, float)) and s3m10y_bps < 0:
        ACTIVE_REGIME = "high_rate"
    else:
        ACTIVE_REGIME = "normal"

def reload() -> None:
    """Hot-reload thresholds from disk (useful for live recalibration)."""
    global THRESHOLDS
    THRESHOLDS = _load_yaml()
