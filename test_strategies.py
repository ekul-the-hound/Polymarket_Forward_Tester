"""Tests for strategies.py."""

from __future__ import annotations

import pytest

from simulator import Portfolio
from strategies import (
    BUILTIN_STRATEGIES,
    _compile_custom_code,
    _make_generic_threshold,
    contrarian,
    default_strategies,
    get_strategy_func,
    mean_reversion,
    momentum,
    threshold_high,
    threshold_low,
    volume_spike,
)


@pytest.fixture
def empty_portfolio():
    return Portfolio(initial_balance=1000.0, max_position_size=100.0)


# ---------------------------------------------------------------------------
# Default strategies
# ---------------------------------------------------------------------------


class TestDefaultStrategies:
    def test_returns_list(self):
        strats = default_strategies()
        assert isinstance(strats, list)
        assert len(strats) > 0

    def test_each_has_required_keys(self):
        for s in default_strategies():
            assert "name" in s
            assert "target_market" in s
            assert "params" in s

    def test_returns_copy(self):
        a = default_strategies()
        b = default_strategies()
        a.append({"name": "X"})
        assert len(b) < len(a)


# ---------------------------------------------------------------------------
# Built-ins
# ---------------------------------------------------------------------------


class TestThresholdHigh:
    def test_buys_yes_when_below(self, empty_portfolio):
        market = {"condition_id": "m", "yes_price": 0.50, "no_price": 0.50}
        result = threshold_high(market, empty_portfolio, {})
        assert len(result) == 1
        assert result[0]["action"] == "buy"
        assert result[0]["side"] == "yes"

    def test_no_action_when_in_band(self, empty_portfolio):
        market = {"condition_id": "m", "yes_price": 0.66, "no_price": 0.34}
        result = threshold_high(market, empty_portfolio, {})
        assert result == []

    def test_sells_when_above(self, empty_portfolio):
        empty_portfolio.open_position("t", "m", "Q?", "yes", 10, 0.5)
        market = {"condition_id": "m", "yes_price": 0.75, "no_price": 0.25}
        result = threshold_high(market, empty_portfolio, {})
        assert len(result) == 1
        assert result[0]["action"] == "sell"


class TestThresholdLow:
    def test_buys_no_when_undervalued(self, empty_portfolio):
        market = {"condition_id": "m", "yes_price": 0.70, "no_price": 0.30}
        result = threshold_low(market, empty_portfolio, {})
        assert len(result) == 1
        assert result[0]["action"] == "buy"
        assert result[0]["side"] == "no"

    def test_no_action_when_in_band(self, empty_portfolio):
        market = {"condition_id": "m", "yes_price": 0.50, "no_price": 0.50}
        result = threshold_low(market, empty_portfolio, {})
        assert result == []


class TestMomentum:
    def test_buys_yes_when_above_band(self, empty_portfolio):
        market = {"yes_price": 0.60}
        result = momentum(market, empty_portfolio, {})
        assert len(result) == 1
        assert result[0]["side"] == "yes"

    def test_buys_no_when_below_band(self, empty_portfolio):
        market = {"yes_price": 0.40}
        result = momentum(market, empty_portfolio, {})
        assert len(result) == 1
        assert result[0]["side"] == "no"

    def test_neutral_in_band(self, empty_portfolio):
        market = {"yes_price": 0.50}
        result = momentum(market, empty_portfolio, {})
        assert result == []


class TestMeanReversion:
    def test_buys_cheap_yes(self, empty_portfolio):
        market = {"condition_id": "m", "yes_price": 0.30}
        result = mean_reversion(market, empty_portfolio, {})
        assert len(result) == 1
        assert result[0]["side"] == "yes"

    def test_buys_cheap_no(self, empty_portfolio):
        market = {"condition_id": "m", "yes_price": 0.70}
        result = mean_reversion(market, empty_portfolio, {})
        assert len(result) == 1
        assert result[0]["side"] == "no"

    def test_exits_at_fair_value(self, empty_portfolio):
        empty_portfolio.open_position("t", "m", "Q?", "yes", 10, 0.3)
        market = {"condition_id": "m", "yes_price": 0.50}
        result = mean_reversion(market, empty_portfolio, {})
        assert any(s["action"] == "sell" for s in result)


class TestVolumeSpike:
    def test_buys_high_volume_cheap(self, empty_portfolio):
        market = {"volume": 200_000, "yes_price": 0.50}
        result = volume_spike(market, empty_portfolio, {})
        assert len(result) == 1

    def test_skips_low_volume(self, empty_portfolio):
        market = {"volume": 10_000, "yes_price": 0.50}
        result = volume_spike(market, empty_portfolio, {})
        assert result == []

    def test_skips_expensive(self, empty_portfolio):
        market = {"volume": 200_000, "yes_price": 0.75}
        result = volume_spike(market, empty_portfolio, {})
        assert result == []

    def test_handles_bad_volume(self, empty_portfolio):
        market = {"volume": "not a number", "yes_price": 0.5}
        result = volume_spike(market, empty_portfolio, {})
        # Treated as 0 volume
        assert result == []


class TestContrarian:
    def test_fades_high(self, empty_portfolio):
        market = {"yes_price": 0.90}
        result = contrarian(market, empty_portfolio, {})
        assert len(result) == 1
        assert result[0]["side"] == "no"

    def test_fades_low(self, empty_portfolio):
        market = {"yes_price": 0.10}
        result = contrarian(market, empty_portfolio, {})
        assert len(result) == 1
        assert result[0]["side"] == "yes"

    def test_neutral_in_middle(self, empty_portfolio):
        market = {"yes_price": 0.50}
        result = contrarian(market, empty_portfolio, {})
        assert result == []


# ---------------------------------------------------------------------------
# Generic threshold factory
# ---------------------------------------------------------------------------


class TestGenericThreshold:
    def test_basic(self, empty_portfolio):
        func = _make_generic_threshold({"threshold": 0.50, "side": "yes", "size": 5})
        market = {"yes_price": 0.40, "no_price": 0.60}
        result = func(market, empty_portfolio, {})
        assert len(result) == 1
        assert result[0]["size"] == 5.0

    def test_no_signal_above_threshold(self, empty_portfolio):
        func = _make_generic_threshold({"threshold": 0.30, "side": "yes", "size": 5})
        market = {"yes_price": 0.50}
        assert func(market, empty_portfolio, {}) == []

    def test_invalid_side_defaults_to_yes(self, empty_portfolio):
        func = _make_generic_threshold({"side": "garbage"})
        # Should not crash
        result = func({"yes_price": 0.30}, empty_portfolio, {})
        assert len(result) == 1

    def test_invalid_threshold_uses_default(self, empty_portfolio):
        func = _make_generic_threshold({"threshold": "bad"})
        # Default 0.5, yes_price 0.30 → buy
        result = func({"yes_price": 0.30}, empty_portfolio, {})
        assert len(result) == 1

    def test_invalid_size_uses_default(self, empty_portfolio):
        func = _make_generic_threshold({"size": "bad"})
        result = func({"yes_price": 0.30}, empty_portfolio, {})
        assert result[0]["size"] == 10.0


# ---------------------------------------------------------------------------
# Custom code compilation
# ---------------------------------------------------------------------------


class TestCustomCode:
    def test_compiles_strategy_func(self):
        code = """
def strategy(market, portfolio, market_data):
    if market.get("yes_price", 0) < 0.4:
        return [{"action": "buy", "side": "yes", "size": 5}]
    return []
"""
        func = _compile_custom_code(code)
        assert func is not None
        assert func({"yes_price": 0.3}, None, {}) == [
            {"action": "buy", "side": "yes", "size": 5}
        ]

    def test_compiles_run_func(self):
        code = """
def run(market, portfolio, market_data):
    return [{"action": "buy", "side": "no", "size": 3}]
"""
        func = _compile_custom_code(code)
        assert func is not None
        result = func({}, None, {})
        assert result[0]["side"] == "no"

    def test_returns_none_when_no_func_defined(self):
        code = "x = 1"
        assert _compile_custom_code(code) is None

    def test_returns_none_on_syntax_error(self):
        assert _compile_custom_code("def x(:") is None

    def test_empty_string_returns_none(self):
        assert _compile_custom_code("") is None

    def test_non_string_returns_none(self):
        assert _compile_custom_code(None) is None  # type: ignore[arg-type]
        assert _compile_custom_code(123) is None  # type: ignore[arg-type]

    def test_safe_builtins_available(self):
        # Should be able to use len(), range(), etc.
        code = """
def strategy(m, p, d):
    sizes = [s for s in range(3) if len(str(s)) > 0]
    return [{"action": "buy", "side": "yes", "size": sum(sizes) + 1}]
"""
        func = _compile_custom_code(code)
        assert func is not None
        result = func({}, None, {})
        assert result[0]["size"] == 4  # sum([0,1,2]) + 1

    def test_dangerous_builtins_absent(self):
        # `open` and `__import__` should not be accessible
        code = """
def strategy(m, p, d):
    open("/etc/passwd")  # should fail
    return []
"""
        func = _compile_custom_code(code)
        assert func is not None
        with pytest.raises(NameError):
            func({}, None, {})


# ---------------------------------------------------------------------------
# get_strategy_func dispatch
# ---------------------------------------------------------------------------


class TestGetStrategyFunc:
    def test_builtin_resolved_by_name(self):
        s = {"name": "BTC Threshold High", "params": {}}
        func = get_strategy_func(s)
        assert func is threshold_high

    def test_unknown_name_falls_back_to_generic(self, empty_portfolio):
        s = {
            "name": "Unknown Strat",
            "params": {"threshold": 0.4, "side": "yes", "size": 7},
        }
        func = get_strategy_func(s)
        assert callable(func)
        result = func({"yes_price": 0.3}, empty_portfolio, {})
        assert result[0]["size"] == 7.0

    def test_custom_code_takes_precedence(self):
        code = """
def strategy(m, p, d):
    return [{"action": "buy", "side": "yes", "size": 999}]
"""
        s = {"name": "BTC Threshold High", "code": code, "params": {}}
        func = get_strategy_func(s)
        result = func({}, None, {})
        assert result[0]["size"] == 999

    def test_broken_code_falls_back_to_builtin(self):
        s = {"name": "BTC Threshold High", "code": "def x(:", "params": {}}
        func = get_strategy_func(s)
        # Should fall back to threshold_high
        assert func is threshold_high

    def test_missing_params_doesnt_crash(self):
        s = {"name": "Unknown"}
        func = get_strategy_func(s)
        assert callable(func)


class TestBuiltinRegistry:
    def test_all_callable(self):
        for name, func in BUILTIN_STRATEGIES.items():
            assert callable(func), f"{name} not callable"

    def test_all_accept_signature(self, empty_portfolio):
        for name, func in BUILTIN_STRATEGIES.items():
            # Should accept (market, portfolio, market_data) without error
            try:
                result = func({"condition_id": "m", "yes_price": 0.5, "no_price": 0.5, "volume": 0}, empty_portfolio, {})
                assert isinstance(result, list)
            except Exception as e:
                pytest.fail(f"{name} crashed on minimal input: {e}")
