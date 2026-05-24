"""
Paper-trading engine.

Key invariants:
* `Position.entry_price` is the price PAID for the side that was bought.
  For YES positions it's the YES-token price; for NO positions it's the
  NO-token price (= 1 - yes_price at the time of entry).
* PnL formula is `(current_price - entry_price) * size` for BOTH sides,
  because we always track the price of the side held.
* Prices in `market_data` are keyed by `condition_id` — the same key used
  for `Position.market_id` — so `update_prices` resolves cleanly.
"""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Domain objects
# ---------------------------------------------------------------------------


@dataclass
class Position:
    market_id: str            # condition_id
    question: str
    side: str                 # "yes" or "no"
    size: float
    entry_price: float        # price paid for the side held
    current_price: float      # latest price for the side held
    entry_time: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def unrealized_pnl(self) -> float:
        """PnL = (current - entry) * size regardless of side, because we
        store the price for whichever side was bought."""
        return round((self.current_price - self.entry_price) * self.size, 4)

    @property
    def pnl_pct(self) -> float:
        if self.entry_price <= 0:
            return 0.0
        return round((self.current_price - self.entry_price) / self.entry_price * 100, 2)


@dataclass
class Trade:
    timestamp: datetime
    strategy: str
    market_id: str
    question: str
    action: str               # "BUY_YES", "BUY_NO", "SELL_YES", "SELL_NO"
    side: str
    size: float
    price: float
    pnl: float = 0.0


# ---------------------------------------------------------------------------
# Portfolio
# ---------------------------------------------------------------------------


class Portfolio:
    """Tracks cash, positions, trade history, and equity over time."""

    def __init__(
        self,
        initial_balance: float = 1000.0,
        max_position_size: float = 100.0,
        max_history_points: int = 3600,
    ):
        if initial_balance < 0:
            raise ValueError("initial_balance must be non-negative")
        if max_position_size <= 0:
            raise ValueError("max_position_size must be positive")
        if max_history_points <= 0:
            raise ValueError("max_history_points must be positive")

        self.initial_balance = float(initial_balance)
        self.balance = float(initial_balance)
        self.max_position_size = float(max_position_size)
        self.positions: dict[str, Position] = {}     # keyed by "market_id_side"
        self.trades: list[Trade] = []
        # deque caps memory automatically
        self.equity_history: deque[dict[str, Any]] = deque(maxlen=max_history_points)

    # -- aggregate metrics --------------------------------------------------

    @property
    def total_equity(self) -> float:
        """Cash + market value of all open positions (size * current_price)."""
        positions_market_value = sum(p.size * p.current_price for p in self.positions.values())
        return round(self.balance + positions_market_value, 4)

    @property
    def total_pnl(self) -> float:
        return round(self.total_equity - self.initial_balance, 4)

    @property
    def total_pnl_pct(self) -> float:
        if self.initial_balance <= 0:
            return 0.0
        return round(self.total_pnl / self.initial_balance * 100, 2)

    @property
    def win_rate(self) -> float:
        closed = [t for t in self.trades if t.action.startswith("SELL")]
        if not closed:
            return 0.0
        wins = sum(1 for t in closed if t.pnl > 0)
        return round(wins / len(closed) * 100, 1)

    # -- trade actions ------------------------------------------------------

    def open_position(
        self,
        strategy_name: str,
        market_id: str,
        question: str,
        side: str,
        size: float,
        price: float,
    ) -> bool:
        """Open or add to a position. Returns True on success."""
        side = side.lower().strip()
        if side not in {"yes", "no"}:
            logger.debug("Invalid side %r", side)
            return False
        if not market_id:
            logger.debug("Missing market_id")
            return False
        if size <= 0:
            logger.debug("Invalid size %s", size)
            return False
        if not (0 < price < 1):
            logger.debug("Invalid price %s for prediction market", price)
            return False

        size = min(float(size), self.max_position_size)
        cost = size * price
        if cost > self.balance:
            logger.debug("Insufficient balance: need %.4f, have %.4f", cost, self.balance)
            return False

        pos_key = f"{market_id}_{side}"
        if pos_key in self.positions:
            # Average into existing position
            existing = self.positions[pos_key]
            total_size = existing.size + size
            avg_price = (existing.entry_price * existing.size + price * size) / total_size
            existing.size = round(total_size, 4)
            existing.entry_price = round(avg_price, 4)
            existing.current_price = round(price, 4)
        else:
            self.positions[pos_key] = Position(
                market_id=market_id,
                question=question,
                side=side,
                size=round(size, 4),
                entry_price=round(price, 4),
                current_price=round(price, 4),
            )

        self.balance = round(self.balance - cost, 4)
        self.trades.append(
            Trade(
                timestamp=datetime.now(timezone.utc),
                strategy=strategy_name,
                market_id=market_id,
                question=question,
                action=f"BUY_{side.upper()}",
                side=side,
                size=round(size, 4),
                price=round(price, 4),
            )
        )
        return True

    def close_position(
        self,
        market_id: str,
        side: str,
        price: float,
        strategy_name: str = "",
    ) -> float:
        """Close a position fully. Returns realized PnL (0 if no position)."""
        side = side.lower().strip()
        pos_key = f"{market_id}_{side}"
        pos = self.positions.pop(pos_key, None)
        if pos is None:
            return 0.0
        if not (0 < price < 1):
            logger.debug("Invalid close price %s — putting position back", price)
            self.positions[pos_key] = pos
            return 0.0

        pos.current_price = round(price, 4)
        pnl = pos.unrealized_pnl
        proceeds = pos.size * price
        self.balance = round(self.balance + proceeds, 4)

        self.trades.append(
            Trade(
                timestamp=datetime.now(timezone.utc),
                strategy=strategy_name or "manual",
                market_id=market_id,
                question=pos.question,
                action=f"SELL_{side.upper()}",
                side=side,
                size=pos.size,
                price=round(price, 4),
                pnl=round(pnl, 4),
            )
        )
        return pnl

    def update_prices(self, yes_price_by_market: dict[str, float]) -> None:
        """Refresh `current_price` for every open position.

        `yes_price_by_market` is `{condition_id: yes_price}`. For NO
        positions we store `1 - yes_price` as current_price (because
        Position tracks the price of the side held).
        """
        for pos in self.positions.values():
            yes_price = yes_price_by_market.get(pos.market_id)
            if yes_price is None:
                continue
            if not (0 < yes_price < 1):
                continue
            if pos.side == "yes":
                pos.current_price = round(yes_price, 4)
            else:
                pos.current_price = round(1.0 - yes_price, 4)

    def snapshot(self) -> dict[str, Any]:
        """Append a point to equity_history. Returns the snapshot."""
        snap = {
            "ts": datetime.now(timezone.utc),
            "balance": self.balance,
            "equity": self.total_equity,
            "pnl": self.total_pnl,
            "pnl_pct": self.total_pnl_pct,
            "open_positions": len(self.positions),
            "total_trades": len(self.trades),
        }
        self.equity_history.append(snap)
        return snap


# ---------------------------------------------------------------------------
# Simulator
# ---------------------------------------------------------------------------


class Simulator:
    """Runs strategy functions against market data and records paper trades."""

    def __init__(self, portfolio: Portfolio, max_markets_per_key: int = 5):
        if max_markets_per_key <= 0:
            raise ValueError("max_markets_per_key must be positive")
        self.portfolio = portfolio
        self.max_markets_per_key = max_markets_per_key
        self.cycle_count: int = 0

    def execute_strategy(
        self,
        strategy_func: Callable[..., Any],
        strategy_name: str,
        market: dict[str, Any],
        market_data: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Run a single strategy against a single market. Returns executed signals."""
        try:
            raw = strategy_func(market, self.portfolio, market_data or {})
        except Exception as exc:
            logger.error("Strategy %r raised: %s", strategy_name, exc)
            return []

        if raw is None:
            return []
        if isinstance(raw, dict):
            signals = [raw]
        elif isinstance(raw, list):
            signals = raw
        else:
            logger.debug("Strategy %r returned non-signal type %s", strategy_name, type(raw))
            return []

        executed: list[dict[str, Any]] = []
        market_id = market.get("condition_id", "")
        question = market.get("question", "")

        for sig in signals:
            if not isinstance(sig, dict):
                continue
            action = str(sig.get("action", "")).lower()
            side = str(sig.get("side", "yes")).lower()
            try:
                size = float(sig.get("size", 0))
            except (TypeError, ValueError):
                continue

            price_key = "yes_price" if side == "yes" else "no_price"
            try:
                price = float(market.get(price_key, 0.50))
            except (TypeError, ValueError):
                continue

            if action == "buy" and size > 0:
                ok = self.portfolio.open_position(
                    strategy_name=strategy_name,
                    market_id=market_id,
                    question=question,
                    side=side,
                    size=size,
                    price=price,
                )
                if ok:
                    executed.append({"action": "buy", "side": side, "size": size, "price": price})
            elif action == "sell":
                pnl = self.portfolio.close_position(market_id, side, price, strategy_name)
                if pnl != 0.0 or f"{market_id}_{side}" not in self.portfolio.positions:
                    executed.append({"action": "sell", "side": side, "pnl": pnl, "price": price})

        return executed

    def run_cycle(
        self,
        strategies: list[dict[str, Any]],
        market_data: dict[str, dict[str, Any]],
        strategy_funcs: dict[str, Callable[..., Any]],
    ) -> dict[str, list[dict[str, Any]]]:
        """Execute one full simulation pass and snapshot the portfolio."""
        self.cycle_count += 1

        # 1. Refresh all positions with latest prices (single combined map)
        combined_prices: dict[str, float] = {}
        for md in market_data.values():
            prices = md.get("prices") or {}
            if isinstance(prices, dict):
                combined_prices.update(prices)
        self.portfolio.update_prices(combined_prices)

        # 2. Run each strategy against its target market's data
        cycle_results: dict[str, list[dict[str, Any]]] = {}
        for strat in strategies:
            name = strat.get("name", "")
            key = strat.get("target_market", "general")
            func = strategy_funcs.get(name)
            if func is None:
                continue

            md = market_data.get(key, {"markets": []})
            markets_list = (md.get("markets") or [])[: self.max_markets_per_key]
            strat_signals: list[dict[str, Any]] = []
            for market in markets_list:
                executed = self.execute_strategy(func, name, market, md)
                strat_signals.extend(executed)
            cycle_results[name] = strat_signals

        # 3. Snapshot equity after all trades
        self.portfolio.snapshot()
        return cycle_results
