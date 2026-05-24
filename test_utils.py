"""Tests for utils.py."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from utils import (
    check_duplicate_name,
    data_age_seconds,
    equity_to_dataframe,
    export_state_json,
    export_trades_csv,
    format_currency,
    format_delta_color,
    format_pct,
    get_unique_markets,
    load_config,
    normalize_market_key,
    trades_to_dataframe,
    validate_strategy,
)


# ---------------------------------------------------------------------------
# normalize_market_key
# ---------------------------------------------------------------------------


class TestNormalizeMarketKey:
    def test_none_returns_general(self):
        assert normalize_market_key(None) == "general"

    def test_empty_string_returns_general(self):
        assert normalize_market_key("") == "general"

    def test_whitespace_only_returns_general(self):
        assert normalize_market_key("   ") == "general"

    def test_lowercases(self):
        assert normalize_market_key("BITCOIN-1H") == "bitcoin-1h"

    def test_strips_whitespace(self):
        assert normalize_market_key("  bitcoin-1h  ") == "bitcoin-1h"

    def test_passes_through_normal(self):
        assert normalize_market_key("bitcoin-1h") == "bitcoin-1h"


# ---------------------------------------------------------------------------
# get_unique_markets
# ---------------------------------------------------------------------------


class TestGetUniqueMarkets:
    def test_empty(self):
        assert get_unique_markets([]) == []

    def test_none(self):
        assert get_unique_markets(None) == []  # type: ignore[arg-type]

    def test_single(self):
        strats = [{"name": "s1", "target_market": "bitcoin-1h"}]
        assert get_unique_markets(strats) == ["bitcoin-1h"]

    def test_deduplicates(self):
        strats = [
            {"name": "s1", "target_market": "bitcoin-1h"},
            {"name": "s2", "target_market": "bitcoin-1h"},
            {"name": "s3", "target_market": "ethereum"},
        ]
        assert get_unique_markets(strats) == ["bitcoin-1h", "ethereum"]

    def test_case_insensitive_dedup(self):
        strats = [
            {"name": "s1", "target_market": "Bitcoin-1H"},
            {"name": "s2", "target_market": "BITCOIN-1H"},
        ]
        assert get_unique_markets(strats) == ["bitcoin-1h"]

    def test_missing_target_defaults_to_general(self):
        strats = [{"name": "s1"}]
        assert get_unique_markets(strats) == ["general"]

    def test_preserves_insertion_order(self):
        strats = [
            {"name": "s1", "target_market": "zebra"},
            {"name": "s2", "target_market": "apple"},
            {"name": "s3", "target_market": "monkey"},
        ]
        assert get_unique_markets(strats) == ["zebra", "apple", "monkey"]

    def test_skips_non_dicts(self):
        strats = [{"name": "s1", "target_market": "bitcoin"}, "not-a-dict", None]
        assert get_unique_markets(strats) == ["bitcoin"]


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------


class TestFormatCurrency:
    @pytest.mark.parametrize(
        "value,expected",
        [
            (0, "$0.00"),
            (100, "$100.00"),
            (1234.567, "$1,234.57"),
            (-50, "-$50.00"),
            (-1234.5, "-$1,234.50"),
            (0.001, "$0.00"),
        ],
    )
    def test_values(self, value, expected):
        assert format_currency(value) == expected

    def test_handles_non_numeric(self):
        assert format_currency("not a number") == "$0.00"  # type: ignore[arg-type]

    def test_handles_none(self):
        assert format_currency(None) == "$0.00"  # type: ignore[arg-type]


class TestFormatPct:
    @pytest.mark.parametrize(
        "value,expected",
        [(0, "+0.00%"), (5.123, "+5.12%"), (-2.5, "-2.50%"), (100, "+100.00%")],
    )
    def test_values(self, value, expected):
        assert format_pct(value) == expected

    def test_handles_invalid(self):
        assert format_pct("oops") == "+0.00%"  # type: ignore[arg-type]


class TestFormatDeltaColor:
    @pytest.mark.parametrize(
        "value,expected",
        [(0, "normal"), (1, "normal"), (-1, "inverse"), (0.0, "normal"), (-0.01, "inverse")],
    )
    def test_values(self, value, expected):
        assert format_delta_color(value) == expected

    def test_invalid_returns_off(self):
        assert format_delta_color("nope") == "off"  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# data_age_seconds
# ---------------------------------------------------------------------------


class TestDataAgeSeconds:
    def test_empty_returns_negative(self):
        assert data_age_seconds({}) == -1.0

    def test_fresh(self):
        now = datetime.now(timezone.utc)
        md = {"key1": {"ts": now}}
        assert data_age_seconds(md) < 1.0

    def test_stale(self):
        old = datetime.now(timezone.utc) - timedelta(seconds=30)
        md = {"key1": {"ts": old}}
        age = data_age_seconds(md)
        assert 29 <= age <= 32

    def test_uses_oldest_across_keys(self):
        now = datetime.now(timezone.utc)
        md = {
            "fresh": {"ts": now},
            "old": {"ts": now - timedelta(seconds=10)},
        }
        age = data_age_seconds(md)
        assert age >= 10

    def test_naive_datetime_handled(self):
        # Datetime without tzinfo shouldn't crash. Build a naive timestamp
        # the modern way (strip tzinfo from a tz-aware now) so we don't
        # trip the Py3.12 deprecation on utcnow().
        naive = (datetime.now(timezone.utc) - timedelta(seconds=5)).replace(tzinfo=None)
        md = {"k": {"ts": naive}}
        age = data_age_seconds(md)
        assert age >= 0

    def test_missing_ts_returns_negative(self):
        md = {"k": {"markets": []}}
        assert data_age_seconds(md) == -1.0


# ---------------------------------------------------------------------------
# validate_strategy
# ---------------------------------------------------------------------------


class TestValidateStrategy:
    def test_valid(self):
        s = {"name": "Test", "target_market": "bitcoin-1h", "params": {}}
        ok, msg = validate_strategy(s)
        assert ok is True
        assert msg == "OK"

    def test_missing_name(self):
        s = {"target_market": "bitcoin"}
        ok, msg = validate_strategy(s)
        assert ok is False
        assert "name" in msg.lower()

    def test_empty_name(self):
        ok, _ = validate_strategy({"name": "  ", "target_market": "btc"})
        assert ok is False

    def test_missing_target(self):
        ok, msg = validate_strategy({"name": "Test"})
        assert ok is False
        assert "target" in msg.lower()

    def test_name_too_long(self):
        ok, _ = validate_strategy(
            {"name": "x" * 101, "target_market": "btc"}
        )
        assert ok is False

    def test_target_too_long(self):
        ok, _ = validate_strategy(
            {"name": "Test", "target_market": "x" * 101}
        )
        assert ok is False

    def test_params_not_dict(self):
        ok, _ = validate_strategy(
            {"name": "Test", "target_market": "btc", "params": "not a dict"}
        )
        assert ok is False

    def test_params_none_is_ok(self):
        ok, _ = validate_strategy(
            {"name": "Test", "target_market": "btc", "params": None}
        )
        assert ok is True

    def test_non_dict_input(self):
        ok, _ = validate_strategy("not a dict")  # type: ignore[arg-type]
        assert ok is False


# ---------------------------------------------------------------------------
# check_duplicate_name
# ---------------------------------------------------------------------------


class TestCheckDuplicateName:
    def test_empty_list(self):
        assert check_duplicate_name([], "anything") is False

    def test_match(self):
        strats = [{"name": "Alpha"}]
        assert check_duplicate_name(strats, "Alpha") is True

    def test_case_insensitive(self):
        strats = [{"name": "Alpha"}]
        assert check_duplicate_name(strats, "ALPHA") is True
        assert check_duplicate_name(strats, "alpha") is True

    def test_no_match(self):
        strats = [{"name": "Alpha"}]
        assert check_duplicate_name(strats, "Beta") is False

    def test_whitespace_normalized(self):
        strats = [{"name": "Alpha"}]
        assert check_duplicate_name(strats, "  alpha  ") is True


# ---------------------------------------------------------------------------
# DataFrame builders
# ---------------------------------------------------------------------------


class TestTradesToDataFrame:
    def test_empty(self):
        df = trades_to_dataframe([])
        assert df.empty
        assert "Strategy" in df.columns

    def test_populated(self):
        from simulator import Trade

        t = Trade(
            timestamp=datetime.now(timezone.utc),
            strategy="S1",
            market_id="m1",
            question="Test Q?",
            action="BUY_YES",
            side="yes",
            size=10.0,
            price=0.5,
            pnl=0.0,
        )
        df = trades_to_dataframe([t])
        assert len(df) == 1
        assert df.iloc[0]["Strategy"] == "S1"
        assert df.iloc[0]["Action"] == "BUY_YES"


class TestEquityToDataFrame:
    def test_empty(self):
        df = equity_to_dataframe([])
        assert df.empty
        assert "equity" in df.columns

    def test_populated(self):
        history = [
            {"ts": datetime.now(timezone.utc), "balance": 1000, "equity": 1000, "pnl": 0,
             "pnl_pct": 0, "open_positions": 0, "total_trades": 0}
        ]
        df = equity_to_dataframe(history)
        assert len(df) == 1


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------


class TestExportTradesCSV:
    def test_empty_returns_header_only(self):
        csv_text = export_trades_csv([])
        lines = [l for l in csv_text.splitlines() if l]
        assert len(lines) == 1  # header
        assert "Strategy" in lines[0]

    def test_with_trades(self):
        from simulator import Trade

        t = Trade(
            timestamp=datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc),
            strategy="S1",
            market_id="m1",
            question="Test?",
            action="BUY_YES",
            side="yes",
            size=10.0,
            price=0.5,
        )
        csv_text = export_trades_csv([t])
        assert "S1" in csv_text
        assert "BUY_YES" in csv_text
        assert "2026-01-01" in csv_text


class TestExportStateJSON:
    def test_minimal(self):
        out = export_state_json({"balance": 1000}, [], {})
        data = json.loads(out)
        assert data["portfolio"]["balance"] == 1000
        assert data["strategies"] == []
        assert "exported_at" in data

    def test_with_strategies_and_keys(self):
        out = export_state_json(
            {"balance": 500.5},
            [{"name": "S1", "target_market": "btc"}],
            {"btc": {}, "eth": {}},
        )
        data = json.loads(out)
        assert data["portfolio"]["balance"] == 500.5
        assert len(data["strategies"]) == 1
        assert set(data["market_keys"]) == {"btc", "eth"}

    def test_datetime_serialized(self):
        out = export_state_json({"ts": datetime(2026, 1, 1, tzinfo=timezone.utc)}, [], {})
        data = json.loads(out)
        assert "2026-01-01" in data["portfolio"]["ts"]


# ---------------------------------------------------------------------------
# load_config (legacy helper)
# ---------------------------------------------------------------------------


class TestLoadConfig:
    def test_missing_file_returns_empty(self, tmp_path):
        result = load_config(str(tmp_path / "nope.yaml"))
        assert result == {}

    def test_valid_file(self, tmp_path):
        f = tmp_path / "cfg.yaml"
        f.write_text("app:\n  title: Test\nfoo: bar\n")
        result = load_config(str(f))
        assert result["app"]["title"] == "Test"
        assert result["foo"] == "bar"

    def test_invalid_yaml_returns_empty(self, tmp_path):
        f = tmp_path / "bad.yaml"
        f.write_text("this: is: not: valid: yaml: [\n")
        result = load_config(str(f))
        assert result == {}

    def test_non_dict_top_level(self, tmp_path):
        f = tmp_path / "list.yaml"
        f.write_text("- one\n- two\n")
        result = load_config(str(f))
        assert result == {}
