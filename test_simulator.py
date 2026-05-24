"""Tests for simulator.py — paper-trading engine."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from simulator import Portfolio, Position, Simulator, Trade


# ---------------------------------------------------------------------------
# Position
# ---------------------------------------------------------------------------


class TestPosition:
    def test_yes_position_pnl_positive(self):
        p = Position(
            market_id="m1",
            question="Q?",
            side="yes",
            size=10.0,
            entry_price=0.40,
            current_price=0.60,
        )
        # PnL = (0.60 - 0.40) * 10 = +2.00
        assert p.unrealized_pnl == 2.0
        assert p.pnl_pct == 50.0

    def test_yes_position_pnl_negative(self):
        p = Position("m1", "Q?", "yes", 10.0, 0.60, 0.40)
        # PnL = (0.40 - 0.60) * 10 = -2.00
        assert p.unrealized_pnl == -2.0
        assert p.pnl_pct == -33.33

    def test_no_position_pnl_positive(self):
        # We bought NO at 0.40; NO has since risen to 0.60. We should be up.
        p = Position("m1", "Q?", "no", 10.0, 0.40, 0.60)
        assert p.unrealized_pnl == 2.0
        assert p.pnl_pct == 50.0

    def test_no_position_pnl_negative(self):
        p = Position("m1", "Q?", "no", 10.0, 0.60, 0.40)
        assert p.unrealized_pnl == -2.0

    def test_zero_entry_price_safe(self):
        p = Position("m1", "Q?", "yes", 10.0, 0.0, 0.5)
        assert p.pnl_pct == 0.0


# ---------------------------------------------------------------------------
# Portfolio — construction
# ---------------------------------------------------------------------------


class TestPortfolioInit:
    def test_default_state(self, fresh_portfolio):
        p = fresh_portfolio
        assert p.balance == 1000.0
        assert p.total_equity == 1000.0
        assert p.total_pnl == 0.0
        assert p.total_pnl_pct == 0.0
        assert p.win_rate == 0.0
        assert len(p.positions) == 0
        assert len(p.trades) == 0

    def test_negative_balance_rejected(self):
        with pytest.raises(ValueError):
            Portfolio(initial_balance=-1)

    def test_zero_max_position_rejected(self):
        with pytest.raises(ValueError):
            Portfolio(max_position_size=0)

    def test_zero_history_rejected(self):
        with pytest.raises(ValueError):
            Portfolio(max_history_points=0)


# ---------------------------------------------------------------------------
# open_position
# ---------------------------------------------------------------------------


class TestOpenPosition:
    def test_basic_open(self, fresh_portfolio):
        ok = fresh_portfolio.open_position("S1", "m1", "Q?", "yes", 10, 0.5)
        assert ok is True
        assert fresh_portfolio.balance == 995.0  # 1000 - 10*0.5
        assert "m1_yes" in fresh_portfolio.positions
        assert len(fresh_portfolio.trades) == 1
        assert fresh_portfolio.trades[0].action == "BUY_YES"

    def test_open_no_side(self, fresh_portfolio):
        ok = fresh_portfolio.open_position("S1", "m1", "Q?", "no", 10, 0.3)
        assert ok is True
        pos = fresh_portfolio.positions["m1_no"]
        assert pos.side == "no"
        assert pos.entry_price == 0.3
        assert fresh_portfolio.balance == 997.0

    def test_size_capped_at_max(self, fresh_portfolio):
        ok = fresh_portfolio.open_position("S1", "m1", "Q?", "yes", 9999, 0.5)
        assert ok is True
        # max_position_size=100, so size becomes 100
        assert fresh_portfolio.positions["m1_yes"].size == 100.0
        assert fresh_portfolio.balance == 950.0  # 1000 - 100*0.5

    def test_insufficient_balance(self, fresh_portfolio):
        # Try to spend more than balance
        ok = fresh_portfolio.open_position("S1", "m1", "Q?", "yes", 100, 0.99)
        # 100 * 0.99 = 99 — fits
        assert ok is True
        # Now spend the rest
        ok2 = fresh_portfolio.open_position("S1", "m2", "Q?", "yes", 100, 0.99)
        # Need another 99, balance is 901 — fits
        assert ok2 is True

    def test_insufficient_balance_rejected(self):
        p = Portfolio(initial_balance=5.0, max_position_size=100.0)
        ok = p.open_position("S1", "m1", "Q?", "yes", 100, 0.5)
        # 100 * 0.5 = 50, balance only 5 → reject
        assert ok is False
        assert p.balance == 5.0
        assert len(p.positions) == 0
        assert len(p.trades) == 0

    def test_zero_size_rejected(self, fresh_portfolio):
        assert fresh_portfolio.open_position("S1", "m1", "Q?", "yes", 0, 0.5) is False

    def test_negative_size_rejected(self, fresh_portfolio):
        assert fresh_portfolio.open_position("S1", "m1", "Q?", "yes", -5, 0.5) is False

    def test_invalid_side_rejected(self, fresh_portfolio):
        assert fresh_portfolio.open_position("S1", "m1", "Q?", "maybe", 10, 0.5) is False

    def test_empty_market_id_rejected(self, fresh_portfolio):
        assert fresh_portfolio.open_position("S1", "", "Q?", "yes", 10, 0.5) is False

    @pytest.mark.parametrize("price", [0.0, 1.0, -0.1, 1.1, 2.0])
    def test_invalid_price_rejected(self, fresh_portfolio, price):
        assert fresh_portfolio.open_position("S1", "m1", "Q?", "yes", 10, price) is False

    def test_averaging(self, fresh_portfolio):
        fresh_portfolio.open_position("S1", "m1", "Q?", "yes", 10, 0.4)
        fresh_portfolio.open_position("S1", "m1", "Q?", "yes", 10, 0.6)
        pos = fresh_portfolio.positions["m1_yes"]
        assert pos.size == 20.0
        # Avg: (0.4*10 + 0.6*10) / 20 = 0.5
        assert pos.entry_price == 0.5

    def test_case_insensitive_side(self, fresh_portfolio):
        ok = fresh_portfolio.open_position("S1", "m1", "Q?", "YES", 10, 0.5)
        assert ok is True
        assert "m1_yes" in fresh_portfolio.positions


# ---------------------------------------------------------------------------
# close_position
# ---------------------------------------------------------------------------


class TestClosePosition:
    def test_basic_close(self, fresh_portfolio):
        fresh_portfolio.open_position("S1", "m1", "Q?", "yes", 10, 0.4)
        pnl = fresh_portfolio.close_position("m1", "yes", 0.6, "S1")
        assert pnl == 2.0  # (0.6 - 0.4) * 10
        assert "m1_yes" not in fresh_portfolio.positions
        # balance = 1000 - 4 (buy) + 6 (sell) = 1002
        assert fresh_portfolio.balance == 1002.0
        assert len(fresh_portfolio.trades) == 2
        assert fresh_portfolio.trades[-1].action == "SELL_YES"
        assert fresh_portfolio.trades[-1].pnl == 2.0

    def test_no_side_close(self, fresh_portfolio):
        # Buy NO at 0.4, NO rises to 0.6 → we profit
        fresh_portfolio.open_position("S1", "m1", "Q?", "no", 10, 0.4)
        pnl = fresh_portfolio.close_position("m1", "no", 0.6, "S1")
        assert pnl == 2.0

    def test_close_nonexistent_returns_zero(self, fresh_portfolio):
        pnl = fresh_portfolio.close_position("nope", "yes", 0.5)
        assert pnl == 0.0
        assert len(fresh_portfolio.trades) == 0

    def test_close_at_invalid_price_restores(self, fresh_portfolio):
        fresh_portfolio.open_position("S1", "m1", "Q?", "yes", 10, 0.4)
        before_balance = fresh_portfolio.balance
        pnl = fresh_portfolio.close_position("m1", "yes", 1.5)
        assert pnl == 0.0
        # Position should still exist; balance unchanged
        assert "m1_yes" in fresh_portfolio.positions
        assert fresh_portfolio.balance == before_balance


# ---------------------------------------------------------------------------
# update_prices (where the bug was)
# ---------------------------------------------------------------------------


class TestUpdatePrices:
    def test_updates_yes_position(self, fresh_portfolio):
        fresh_portfolio.open_position("S1", "m1", "Q?", "yes", 10, 0.5)
        fresh_portfolio.update_prices({"m1": 0.7})
        assert fresh_portfolio.positions["m1_yes"].current_price == 0.7
        # Unrealized PnL: (0.7 - 0.5) * 10 = 2.0
        assert fresh_portfolio.positions["m1_yes"].unrealized_pnl == 2.0

    def test_updates_no_position(self, fresh_portfolio):
        # Bought NO at 0.3 means YES was 0.7. If YES drops to 0.5, NO is now 0.5.
        # We were paying 0.3 for NO, now NO is 0.5 → profit.
        fresh_portfolio.open_position("S1", "m1", "Q?", "no", 10, 0.3)
        fresh_portfolio.update_prices({"m1": 0.5})  # yes_price = 0.5 → no_price = 0.5
        pos = fresh_portfolio.positions["m1_no"]
        assert pos.current_price == 0.5
        assert pos.unrealized_pnl == 2.0  # (0.5 - 0.3) * 10

    def test_missing_market_unchanged(self, fresh_portfolio):
        fresh_portfolio.open_position("S1", "m1", "Q?", "yes", 10, 0.5)
        fresh_portfolio.update_prices({"other_market": 0.9})
        assert fresh_portfolio.positions["m1_yes"].current_price == 0.5

    def test_invalid_price_skipped(self, fresh_portfolio):
        fresh_portfolio.open_position("S1", "m1", "Q?", "yes", 10, 0.5)
        fresh_portfolio.update_prices({"m1": 1.5})  # out of range
        assert fresh_portfolio.positions["m1_yes"].current_price == 0.5

    def test_empty_map_safe(self, fresh_portfolio):
        fresh_portfolio.open_position("S1", "m1", "Q?", "yes", 10, 0.5)
        fresh_portfolio.update_prices({})
        # Should not crash
        assert fresh_portfolio.positions["m1_yes"].current_price == 0.5


# ---------------------------------------------------------------------------
# Equity & PnL aggregates
# ---------------------------------------------------------------------------


class TestEquityAggregates:
    def test_equity_with_no_positions(self, fresh_portfolio):
        assert fresh_portfolio.total_equity == 1000.0

    def test_equity_after_buy(self, fresh_portfolio):
        # Buy 10 YES at 0.5 → spend 5, position worth 5 → equity unchanged
        fresh_portfolio.open_position("S1", "m1", "Q?", "yes", 10, 0.5)
        assert fresh_portfolio.total_equity == 1000.0

    def test_equity_after_price_change_yes(self, fresh_portfolio):
        fresh_portfolio.open_position("S1", "m1", "Q?", "yes", 10, 0.5)
        fresh_portfolio.update_prices({"m1": 0.7})
        # Position worth 10 * 0.7 = 7, balance = 995, total = 1002
        assert fresh_portfolio.total_equity == 1002.0
        assert fresh_portfolio.total_pnl == 2.0

    def test_equity_after_price_change_no(self, fresh_portfolio):
        fresh_portfolio.open_position("S1", "m1", "Q?", "no", 10, 0.3)
        # balance = 997, position worth 10 * 0.3 = 3, total = 1000
        assert fresh_portfolio.total_equity == 1000.0
        # YES rises to 0.5, NO drops to 0.5 → wait, if YES rises, NO drops.
        # Update with yes_price=0.5: no_price = 0.5
        fresh_portfolio.update_prices({"m1": 0.5})
        # Position worth 10 * 0.5 = 5, balance = 997, total = 1002
        assert fresh_portfolio.total_equity == 1002.0
        assert fresh_portfolio.total_pnl == 2.0

    def test_pnl_pct(self, fresh_portfolio):
        fresh_portfolio.open_position("S1", "m1", "Q?", "yes", 10, 0.5)
        fresh_portfolio.update_prices({"m1": 0.7})
        assert fresh_portfolio.total_pnl_pct == 0.2  # 2 / 1000


class TestWinRate:
    def test_no_trades(self, fresh_portfolio):
        assert fresh_portfolio.win_rate == 0.0

    def test_only_buys(self, fresh_portfolio):
        fresh_portfolio.open_position("S1", "m1", "Q?", "yes", 10, 0.5)
        assert fresh_portfolio.win_rate == 0.0

    def test_winning_close(self, fresh_portfolio):
        fresh_portfolio.open_position("S1", "m1", "Q?", "yes", 10, 0.4)
        fresh_portfolio.close_position("m1", "yes", 0.6, "S1")
        assert fresh_portfolio.win_rate == 100.0

    def test_losing_close(self, fresh_portfolio):
        fresh_portfolio.open_position("S1", "m1", "Q?", "yes", 10, 0.6)
        fresh_portfolio.close_position("m1", "yes", 0.4, "S1")
        assert fresh_portfolio.win_rate == 0.0

    def test_mixed(self, fresh_portfolio):
        # 2 winners, 1 loser → 66.7%
        fresh_portfolio.open_position("S1", "m1", "Q?", "yes", 10, 0.4)
        fresh_portfolio.close_position("m1", "yes", 0.6, "S1")  # +2
        fresh_portfolio.open_position("S1", "m2", "Q?", "yes", 10, 0.4)
        fresh_portfolio.close_position("m2", "yes", 0.5, "S1")  # +1
        fresh_portfolio.open_position("S1", "m3", "Q?", "yes", 10, 0.6)
        fresh_portfolio.close_position("m3", "yes", 0.4, "S1")  # -2
        assert fresh_portfolio.win_rate == 66.7


# ---------------------------------------------------------------------------
# Snapshot / history
# ---------------------------------------------------------------------------


class TestSnapshot:
    def test_snapshot_records(self, fresh_portfolio):
        snap = fresh_portfolio.snapshot()
        assert snap["balance"] == 1000.0
        assert snap["equity"] == 1000.0
        assert len(fresh_portfolio.equity_history) == 1

    def test_history_capped(self):
        p = Portfolio(max_history_points=3)
        for _ in range(10):
            p.snapshot()
        assert len(p.equity_history) == 3


# ---------------------------------------------------------------------------
# Simulator
# ---------------------------------------------------------------------------


class TestSimulator:
    def test_construction(self, fresh_portfolio):
        s = Simulator(fresh_portfolio)
        assert s.cycle_count == 0
        assert s.max_markets_per_key == 5

    def test_invalid_max_markets(self, fresh_portfolio):
        with pytest.raises(ValueError):
            Simulator(fresh_portfolio, max_markets_per_key=0)

    def test_execute_buy_signal(self, fresh_portfolio, sample_market):
        sim = Simulator(fresh_portfolio)

        def strat(market, portfolio, market_data):
            return [{"action": "buy", "side": "yes", "size": 10}]

        executed = sim.execute_strategy(strat, "test_strat", sample_market)
        assert len(executed) == 1
        assert executed[0]["action"] == "buy"
        assert len(fresh_portfolio.positions) == 1

    def test_execute_sell_signal(self, fresh_portfolio, sample_market):
        sim = Simulator(fresh_portfolio)
        fresh_portfolio.open_position(
            "t", sample_market["condition_id"], sample_market["question"], "yes", 10, 0.4
        )

        def strat(market, portfolio, market_data):
            return [{"action": "sell", "side": "yes", "size": 0}]

        # Update market price so close happens at 0.55
        executed = sim.execute_strategy(strat, "t", sample_market)
        assert len(executed) == 1
        assert executed[0]["action"] == "sell"
        assert len(fresh_portfolio.positions) == 0

    def test_strategy_returns_dict(self, fresh_portfolio, sample_market):
        sim = Simulator(fresh_portfolio)

        def strat(market, portfolio, market_data):
            return {"action": "buy", "side": "yes", "size": 10}

        executed = sim.execute_strategy(strat, "t", sample_market)
        assert len(executed) == 1

    def test_strategy_returns_none(self, fresh_portfolio, sample_market):
        sim = Simulator(fresh_portfolio)
        executed = sim.execute_strategy(lambda *a: None, "t", sample_market)
        assert executed == []

    def test_strategy_raises_swallowed(self, fresh_portfolio, sample_market):
        sim = Simulator(fresh_portfolio)

        def bad(*a):
            raise RuntimeError("boom")

        executed = sim.execute_strategy(bad, "bad", sample_market)
        assert executed == []
        assert len(fresh_portfolio.positions) == 0

    def test_invalid_signal_type_skipped(self, fresh_portfolio, sample_market):
        sim = Simulator(fresh_portfolio)

        def strat(*a):
            return ["not a dict", {"action": "buy", "side": "yes", "size": 10}]

        executed = sim.execute_strategy(strat, "t", sample_market)
        # Only the valid dict signal is executed
        assert len(executed) == 1

    def test_invalid_size_skipped(self, fresh_portfolio, sample_market):
        sim = Simulator(fresh_portfolio)

        def strat(*a):
            return [{"action": "buy", "side": "yes", "size": "not a number"}]

        executed = sim.execute_strategy(strat, "t", sample_market)
        assert executed == []

    def test_run_cycle_empty_strategies(self, fresh_portfolio):
        sim = Simulator(fresh_portfolio)
        results = sim.run_cycle([], {}, {})
        assert results == {}
        assert sim.cycle_count == 1
        # Snapshot was still taken
        assert len(fresh_portfolio.equity_history) == 1

    def test_run_cycle_full(self, fresh_portfolio, sample_strategies):
        from strategies import get_strategy_func

        sim = Simulator(fresh_portfolio)
        market_data = {
            "bitcoin-1h": {
                "markets": [
                    {
                        "condition_id": "btc1",
                        "question": "BTC?",
                        "yes_price": 0.40,  # below 0.65 → buy YES
                        "no_price": 0.60,
                        "volume": 100_000,
                    }
                ],
                "prices": {"btc1": 0.40},
                "ts": datetime.now(timezone.utc),
            },
            "ethereum-price": {
                "markets": [
                    {
                        "condition_id": "eth1",
                        "question": "ETH?",
                        "yes_price": 0.30,  # below 0.50 threshold → buy YES
                        "no_price": 0.70,
                        "volume": 50_000,
                    }
                ],
                "prices": {"eth1": 0.30},
                "ts": datetime.now(timezone.utc),
            },
        }
        funcs = {s["name"]: get_strategy_func(s) for s in sample_strategies}
        results = sim.run_cycle(sample_strategies, market_data, funcs)
        assert len(results) == 3  # one entry per strategy
        # At least some positions opened
        assert len(fresh_portfolio.positions) > 0

    def test_max_markets_per_key_respected(self, fresh_portfolio):
        sim = Simulator(fresh_portfolio, max_markets_per_key=2)
        many_markets = [
            {
                "condition_id": f"m{i}",
                "question": f"Q{i}?",
                "yes_price": 0.40,
                "no_price": 0.60,
            }
            for i in range(10)
        ]
        market_data = {
            "key1": {
                "markets": many_markets,
                "prices": {f"m{i}": 0.40 for i in range(10)},
                "ts": datetime.now(timezone.utc),
            }
        }
        strats = [{"name": "S1", "target_market": "key1", "params": {}, "code": None}]
        from strategies import _make_generic_threshold
        funcs = {"S1": _make_generic_threshold({"threshold": 0.5, "side": "yes", "size": 5})}
        sim.run_cycle(strats, market_data, funcs)
        # Should have processed only 2 markets
        assert len(fresh_portfolio.positions) == 2
