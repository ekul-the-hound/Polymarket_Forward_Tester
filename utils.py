"""
Utility functions — market grouping, formatting, exports.
"""

from __future__ import annotations

import csv
import io
import json
import logging
from datetime import datetime, timezone
from typing import Any

import pandas as pd

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Market key helpers
# ---------------------------------------------------------------------------


def normalize_market_key(key: str | None) -> str:
    """Lower-case, strip, default to 'general'."""
    if not key:
        return "general"
    norm = str(key).strip().lower()
    return norm or "general"


def get_unique_markets(strategies: list[dict[str, Any]]) -> list[str]:
    """Return deduplicated, normalized target_market keys in insertion order."""
    seen: set[str] = set()
    unique: list[str] = []
    for s in strategies or []:
        if not isinstance(s, dict):
            continue
        key = normalize_market_key(s.get("target_market"))
        if key not in seen:
            seen.add(key)
            unique.append(key)
    return unique


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------


def format_currency(value: float) -> str:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return "$0.00"
    if v < 0:
        return f"-${abs(v):,.2f}"
    return f"${v:,.2f}"


def format_pct(value: float) -> str:
    try:
        return f"{float(value):+.2f}%"
    except (TypeError, ValueError):
        return "+0.00%"


def format_delta_color(value: float) -> str:
    """For st.metric delta_color: 'normal' (green up / red down) or 'inverse'."""
    try:
        return "normal" if float(value) >= 0 else "inverse"
    except (TypeError, ValueError):
        return "off"


# ---------------------------------------------------------------------------
# Data inspection
# ---------------------------------------------------------------------------


def data_age_seconds(market_data: dict[str, dict[str, Any]]) -> float:
    """Return age in seconds of the OLDEST market_data timestamp.

    Returns -1.0 if there are no timestamps yet (caller can render as N/A).
    """
    if not market_data:
        return -1.0
    now = datetime.now(timezone.utc)
    ages: list[float] = []
    for md in market_data.values():
        ts = md.get("ts") if isinstance(md, dict) else None
        if isinstance(ts, datetime):
            # Defensive: handle naive datetimes
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            ages.append((now - ts).total_seconds())
    if not ages:
        return -1.0
    return round(max(ages), 1)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def validate_strategy(strat: dict[str, Any]) -> tuple[bool, str]:
    """Check a strategy dict has the required shape. Returns (ok, message)."""
    if not isinstance(strat, dict):
        return False, "Strategy must be a dictionary."

    name = strat.get("name", "")
    if not isinstance(name, str) or not name.strip():
        return False, "Strategy name is required."
    if len(name) > 100:
        return False, "Strategy name too long (max 100 chars)."

    target = strat.get("target_market", "")
    if not isinstance(target, str) or not target.strip():
        return False, "Target market key is required."
    if len(target) > 100:
        return False, "Target market key too long (max 100 chars)."

    params = strat.get("params", {})
    if params is not None and not isinstance(params, dict):
        return False, "`params` must be a dictionary or null."

    return True, "OK"


def check_duplicate_name(strategies: list[dict[str, Any]], name: str) -> bool:
    """Return True if `name` already exists (case-insensitive) in strategies."""
    norm = name.strip().lower()
    return any(
        isinstance(s, dict) and str(s.get("name", "")).strip().lower() == norm
        for s in strategies
    )


# ---------------------------------------------------------------------------
# DataFrame builders
# ---------------------------------------------------------------------------


def trades_to_dataframe(trades: list) -> pd.DataFrame:
    """Convert a Trade list to a display-friendly DataFrame."""
    cols = ["Timestamp", "Strategy", "Action", "Market", "Side", "Size", "Price", "PnL"]
    if not trades:
        return pd.DataFrame(columns=cols)
    rows = []
    for t in trades:
        question = getattr(t, "question", "") or ""
        market_id = getattr(t, "market_id", "") or ""
        rows.append(
            {
                "Timestamp": t.timestamp.strftime("%H:%M:%S"),
                "Strategy": getattr(t, "strategy", ""),
                "Action": getattr(t, "action", ""),
                "Market": question[:50] if question else market_id[:20],
                "Side": getattr(t, "side", ""),
                "Size": getattr(t, "size", 0.0),
                "Price": getattr(t, "price", 0.0),
                "PnL": getattr(t, "pnl", 0.0),
            }
        )
    return pd.DataFrame(rows)


def equity_to_dataframe(history) -> pd.DataFrame:
    """Convert equity history (deque or list of dicts) to a DataFrame."""
    cols = ["ts", "balance", "equity", "pnl", "pnl_pct", "open_positions", "total_trades"]
    items = list(history) if history else []
    if not items:
        return pd.DataFrame(columns=cols)
    return pd.DataFrame(items)


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------


def export_trades_csv(trades: list) -> str:
    """Export trades to a CSV string."""
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        ["Timestamp", "Strategy", "Action", "Market_ID", "Question", "Side", "Size", "Price", "PnL"]
    )
    for t in trades:
        writer.writerow(
            [
                t.timestamp.isoformat(),
                getattr(t, "strategy", ""),
                getattr(t, "action", ""),
                getattr(t, "market_id", ""),
                getattr(t, "question", ""),
                getattr(t, "side", ""),
                getattr(t, "size", 0.0),
                getattr(t, "price", 0.0),
                getattr(t, "pnl", 0.0),
            ]
        )
    return output.getvalue()


def export_state_json(
    portfolio_data: dict[str, Any],
    strategies: list[dict[str, Any]],
    market_data: dict[str, Any],
) -> str:
    """Serialise current state to JSON. Datetimes become ISO strings."""

    def _default(obj: Any) -> Any:
        if isinstance(obj, datetime):
            return obj.isoformat()
        if hasattr(obj, "__dict__"):
            return {k: v for k, v in obj.__dict__.items() if not k.startswith("_")}
        return str(obj)

    payload = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "portfolio": portfolio_data,
        "strategies": strategies,
        "market_keys": list(market_data.keys()) if market_data else [],
    }
    return json.dumps(payload, default=_default, indent=2)


# ---------------------------------------------------------------------------
# Backwards-compat shim (the old name kept for tests that may import it)
# ---------------------------------------------------------------------------


def load_config(path: str = "config.yaml") -> dict[str, Any]:
    """Lightweight YAML loader. Prefer `config.load_settings()` in app code."""
    import yaml
    from pathlib import Path

    p = Path(path)
    if not p.exists():
        return {}
    try:
        with p.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        return data if isinstance(data, dict) else {}
    except yaml.YAMLError as exc:
        logger.error("YAML parse error: %s", exc)
        return {}
