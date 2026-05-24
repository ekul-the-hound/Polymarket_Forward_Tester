"""
Strategy registry — built-in strategies and dynamic loading from YAML.

Each strategy function has the signature:

    func(market: dict, portfolio: Portfolio, market_data: dict) -> list[Signal]

where Signal = {"action": "buy" | "sell", "side": "yes" | "no", "size": float}.

Returning a single dict (instead of a list) is also accepted. Returning
None or [] means "no action this cycle".
"""

from __future__ import annotations

import builtins as _py_builtins
import logging
from typing import Any, Callable

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Built-in strategies
# ---------------------------------------------------------------------------


def threshold_high(market: dict, portfolio: Any, market_data: dict) -> list[dict]:
    """Buy YES when undervalued (price < threshold). Exit when it overshoots."""
    threshold = 0.65
    size = 10.0
    yes_price = float(market.get("yes_price", 0.50))
    cid = market.get("condition_id", "")

    if yes_price < threshold:
        return [{"action": "buy", "side": "yes", "size": size}]
    if f"{cid}_yes" in portfolio.positions and yes_price > threshold + 0.05:
        return [{"action": "sell", "side": "yes", "size": 0}]
    return []


def threshold_low(market: dict, portfolio: Any, market_data: dict) -> list[dict]:
    """Buy NO when undervalued (no_price < threshold)."""
    threshold = 0.35
    size = 10.0
    no_price = float(market.get("no_price", 0.50))
    cid = market.get("condition_id", "")

    if no_price < threshold:
        return [{"action": "buy", "side": "no", "size": size}]
    if f"{cid}_no" in portfolio.positions and no_price > threshold + 0.05:
        return [{"action": "sell", "side": "no", "size": 0}]
    return []


def momentum(market: dict, portfolio: Any, market_data: dict) -> list[dict]:
    """Simple momentum: buy the dominant side when price deviates from 50%."""
    entry_delta = 0.03
    size = 15.0
    yes_price = float(market.get("yes_price", 0.50))

    if yes_price > 0.50 + entry_delta:
        return [{"action": "buy", "side": "yes", "size": size}]
    if yes_price < 0.50 - entry_delta:
        return [{"action": "buy", "side": "no", "size": size}]
    return []


def mean_reversion(market: dict, portfolio: Any, market_data: dict) -> list[dict]:
    """Buy the cheap side; close positions when price reverts to ~0.50."""
    size = 12.0
    yes_price = float(market.get("yes_price", 0.50))
    cid = market.get("condition_id", "")

    if yes_price < 0.35:
        return [{"action": "buy", "side": "yes", "size": size}]
    if yes_price > 0.65:
        return [{"action": "buy", "side": "no", "size": size}]

    signals: list[dict] = []
    if 0.45 < yes_price < 0.55:
        if f"{cid}_yes" in portfolio.positions:
            signals.append({"action": "sell", "side": "yes", "size": 0})
        if f"{cid}_no" in portfolio.positions:
            signals.append({"action": "sell", "side": "no", "size": 0})
    return signals


def volume_spike(market: dict, portfolio: Any, market_data: dict) -> list[dict]:
    """High-volume markets near coin-flip — bet on YES information flow."""
    size = 8.0
    try:
        volume = float(market.get("volume", 0))
    except (TypeError, ValueError):
        volume = 0.0
    yes_price = float(market.get("yes_price", 0.50))

    if volume > 100_000 and yes_price < 0.60:
        return [{"action": "buy", "side": "yes", "size": size}]
    return []


def contrarian(market: dict, portfolio: Any, market_data: dict) -> list[dict]:
    """Fade extreme prices — bet on overreaction."""
    size = 10.0
    yes_price = float(market.get("yes_price", 0.50))

    if yes_price > 0.85:
        return [{"action": "buy", "side": "no", "size": size}]
    if yes_price < 0.15:
        return [{"action": "buy", "side": "yes", "size": size}]
    return []


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


BUILTIN_STRATEGIES: dict[str, Callable[..., Any]] = {
    "BTC Threshold High": threshold_high,
    "BTC Threshold Low": threshold_low,
    "Trump Election Momentum": momentum,
    "ETH Price Swing": mean_reversion,
    "Volume Spike": volume_spike,
    "Contrarian": contrarian,
}


def default_strategies() -> list[dict[str, Any]]:
    """Return a copy of the default strategy set with target_market keys."""
    return [
        {
            "name": "BTC Threshold High",
            "target_market": "bitcoin-1h",
            "params": {"threshold": 0.65, "side": "yes", "size": 10.0},
            "code": None,
        },
        {
            "name": "BTC Threshold Low",
            "target_market": "bitcoin-1h",
            "params": {"threshold": 0.35, "side": "no", "size": 10.0},
            "code": None,
        },
        {
            "name": "Trump Election Momentum",
            "target_market": "trump-election",
            "params": {"momentum_window": 5, "entry_delta": 0.03, "size": 15.0},
            "code": None,
        },
        {
            "name": "ETH Price Swing",
            "target_market": "ethereum-price",
            "params": {"threshold": 0.50, "side": "yes", "size": 12.0},
            "code": None,
        },
    ]


def _make_generic_threshold(params: dict[str, Any]) -> Callable[..., Any]:
    """Build a strategy function from `params` for unknown strategy names.

    Pure closure — accepts threshold/side/size and emits a buy signal when
    the chosen side's price is below the threshold.
    """
    try:
        threshold = float(params.get("threshold", 0.50))
    except (TypeError, ValueError):
        threshold = 0.50
    side = str(params.get("side", "yes")).lower()
    if side not in {"yes", "no"}:
        side = "yes"
    try:
        size = float(params.get("size", 10.0))
    except (TypeError, ValueError):
        size = 10.0

    def generic_strategy(market: dict, portfolio: Any, market_data: dict) -> list[dict]:
        price_key = f"{side}_price"
        try:
            price = float(market.get(price_key, 0.50))
        except (TypeError, ValueError):
            return []
        if price < threshold:
            return [{"action": "buy", "side": side, "size": size}]
        return []

    return generic_strategy


def _compile_custom_code(code: str) -> Callable[..., Any] | None:
    """Compile a user-provided strategy from a code string.

    NOTE: `exec` is used and is INHERENTLY UNSAFE with untrusted input.
    This is acceptable here only because the code lives in the user's own
    `config.yaml` on their own machine. Do not expose this path to remote
    users.

    The code must define either a function `strategy(market, portfolio, market_data)`
    or `run(market, portfolio, market_data)`.
    """
    if not code or not isinstance(code, str):
        return None
    # A trimmed builtins map so `len`, `range`, math ops etc. still work but
    # filesystem / network / introspection symbols are absent. We pull from
    # the `builtins` module directly because the module-level `__builtins__`
    # name is a dict in imported modules and `getattr(dict, "range", None)`
    # returns None — silently breaking every safe builtin.
    _SAFE_NAMES = (
        "abs", "all", "any", "bool", "dict", "enumerate", "filter", "float",
        "int", "isinstance", "len", "list", "map", "max", "min", "print",
        "range", "round", "set", "sorted", "str", "sum", "tuple", "zip",
        "True", "False", "None",
    )
    safe_builtins = {
        name: getattr(_py_builtins, name)
        for name in _SAFE_NAMES
        if hasattr(_py_builtins, name)
    }

    try:
        local_ns: dict[str, Any] = {}
        exec(code, {"__builtins__": safe_builtins}, local_ns)  # noqa: S102
    except Exception as exc:
        logger.error("Custom strategy code failed to compile: %s", exc)
        return None

    func = local_ns.get("strategy") or local_ns.get("run")
    if callable(func):
        return func
    logger.warning("Custom code did not define `strategy` or `run`")
    return None


def get_strategy_func(strategy: dict[str, Any]) -> Callable[..., Any] | None:
    """Resolve a strategy dict to a callable. Order:

    1. Custom `code` field (if present and compiles).
    2. Built-in matching `name`.
    3. Generic threshold from `params`.
    """
    code = strategy.get("code")
    if code:
        func = _compile_custom_code(code)
        if func is not None:
            return func

    name = strategy.get("name", "")
    if name in BUILTIN_STRATEGIES:
        return BUILTIN_STRATEGIES[name]

    params = strategy.get("params") or {}
    if not isinstance(params, dict):
        params = {}
    return _make_generic_threshold(params)
