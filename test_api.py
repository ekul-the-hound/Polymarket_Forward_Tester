"""
Tests for `polymarket_api`.

Covers the deterministic mock path, header construction, response
normalization, key-based filtering, and the live HTTP code paths via
`aioresponses` mocks.
"""

from __future__ import annotations

import asyncio
import json
import re
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest
from aioresponses import aioresponses

from polymarket_api import (
    _build_headers,
    _jitter_price,
    _normalize_markets,
    fetch_active_markets,
    fetch_all_prices,
    fetch_grouped_markets,
    fetch_market_by_key,
    fetch_price,
    filter_markets_by_key,
    get_mock_markets,
)


# ---------------------------------------------------------------------------
# Mock data helpers
# ---------------------------------------------------------------------------


class TestGetMockMarkets:
    def test_returns_list_of_dicts(self):
        markets = get_mock_markets()
        assert isinstance(markets, list)
        assert len(markets) >= 1
        assert all(isinstance(m, dict) for m in markets)

    def test_required_fields_present(self):
        for m in get_mock_markets():
            for field in (
                "condition_id",
                "question",
                "market_slug",
                "tokens",
                "yes_token",
                "no_token",
                "yes_price",
                "no_price",
                "volume",
                "active",
            ):
                assert field in m, f"missing field {field}"

    def test_seed_makes_output_deterministic(self):
        a = get_mock_markets(seed=42)
        b = get_mock_markets(seed=42)
        assert [m["yes_price"] for m in a] == [m["yes_price"] for m in b]

    def test_different_seeds_diverge(self):
        a = get_mock_markets(seed=1)
        b = get_mock_markets(seed=2)
        # Extremely unlikely to be identical, but compare structure first.
        assert len(a) == len(b)
        assert any(am["yes_price"] != bm["yes_price"] for am, bm in zip(a, b))

    def test_yes_no_prices_complementary(self):
        for m in get_mock_markets(seed=7):
            assert m["yes_price"] + m["no_price"] == pytest.approx(1.0, abs=1e-6)

    def test_does_not_mutate_template(self):
        """Repeated calls must not snowball jitter on a shared template."""
        first = get_mock_markets(seed=99)
        # Re-seed to the same value — should reproduce identical output.
        second = get_mock_markets(seed=99)
        assert [m["yes_price"] for m in first] == [m["yes_price"] for m in second]

    def test_returns_independent_copies(self):
        a = get_mock_markets(seed=10)
        a[0]["yes_price"] = 0.0001
        b = get_mock_markets(seed=10)
        # Mutating `a` must not affect a freshly-built `b`.
        assert b[0]["yes_price"] != 0.0001


class TestJitterPrice:
    def test_stays_within_bounds(self):
        # Hammer the function to make sure clamping holds.
        for base in [0.01, 0.5, 0.99]:
            for _ in range(200):
                jp = _jitter_price(base)
                assert 0.01 <= jp <= 0.99

    def test_extreme_low_clamped(self):
        # base + max negative jitter still must clamp at 0.01.
        for _ in range(100):
            assert _jitter_price(0.01) >= 0.01

    def test_extreme_high_clamped(self):
        for _ in range(100):
            assert _jitter_price(0.99) <= 0.99

    def test_zero_jitter_returns_self(self):
        assert _jitter_price(0.5, jitter=0.0) == pytest.approx(0.5)


# ---------------------------------------------------------------------------
# Header construction
# ---------------------------------------------------------------------------


class TestBuildHeaders:
    def test_no_api_key(self, api_config):
        headers = _build_headers(api_config)
        assert "Authorization" not in headers
        assert headers["Accept"] == "application/json"
        assert "polymarket" in headers["User-Agent"].lower()

    def test_with_api_key(self, api_config):
        from config import APIConfig

        cfg = APIConfig(
            clob_url=api_config.clob_url,
            gamma_url=api_config.gamma_url,
            api_key="secret-key-abc",
            timeout_s=api_config.timeout_s,
            use_mock_data=api_config.use_mock_data,
        )
        headers = _build_headers(cfg)
        assert headers["Authorization"] == "Bearer secret-key-abc"

    def test_empty_api_key_omitted(self, api_config):
        from config import APIConfig

        cfg = APIConfig(
            clob_url=api_config.clob_url,
            gamma_url=api_config.gamma_url,
            api_key="",
            timeout_s=api_config.timeout_s,
            use_mock_data=api_config.use_mock_data,
        )
        headers = _build_headers(cfg)
        assert "Authorization" not in headers


# ---------------------------------------------------------------------------
# Market normalization
# ---------------------------------------------------------------------------


class TestNormalizeMarkets:
    def test_empty_input(self):
        assert _normalize_markets([]) == []

    def test_valid_market(self):
        raw = [
            {
                "condition_id": "abc",
                "question": "Q?",
                "market_slug": "q",
                "tokens": [
                    {"token_id": "y", "outcome": "Yes"},
                    {"token_id": "n", "outcome": "No"},
                ],
                "end_date_iso": "",
                "active": True,
                "volume": "1000",
            }
        ]
        out = _normalize_markets(raw)
        assert len(out) == 1
        m = out[0]
        assert m["condition_id"] == "abc"
        assert m["yes_token"] == "y"
        assert m["no_token"] == "n"
        assert m["volume"] == 1000.0
        assert m["yes_price"] == 0.50
        assert m["no_price"] == 0.50

    def test_skips_non_dict_entries(self):
        raw = [
            "not a dict",
            None,
            42,
            {"condition_id": "ok", "tokens": []},
        ]
        out = _normalize_markets(raw)
        assert len(out) == 1
        assert out[0]["condition_id"] == "ok"

    def test_missing_tokens_field(self):
        out = _normalize_markets([{"condition_id": "x"}])
        assert out[0]["yes_token"] == ""
        assert out[0]["no_token"] == ""

    def test_partial_tokens(self):
        out = _normalize_markets(
            [{"condition_id": "x", "tokens": [{"token_id": "only_yes"}]}]
        )
        assert out[0]["yes_token"] == "only_yes"
        assert out[0]["no_token"] == ""

    def test_non_dict_tokens_skipped(self):
        out = _normalize_markets(
            [{"condition_id": "x", "tokens": ["bad", "alsobad"]}]
        )
        assert out[0]["yes_token"] == ""
        assert out[0]["no_token"] == ""

    def test_falls_back_to_id_field(self):
        out = _normalize_markets([{"id": "fallback-id", "tokens": []}])
        assert out[0]["condition_id"] == "fallback-id"

    def test_invalid_volume_coerced_to_zero(self):
        out = _normalize_markets(
            [{"condition_id": "x", "tokens": [], "volume": "not-a-number"}]
        )
        assert out[0]["volume"] == 0.0

    def test_none_volume(self):
        out = _normalize_markets(
            [{"condition_id": "x", "tokens": [], "volume": None}]
        )
        assert out[0]["volume"] == 0.0


# ---------------------------------------------------------------------------
# Key-based filtering
# ---------------------------------------------------------------------------


class TestFilterMarketsByKey:
    @pytest.fixture
    def universe(self):
        return [
            {"question": "Will Bitcoin be above $70k in 1h?"},
            {"question": "Will Ethereum price exceed $4k?"},
            {"question": "Will Trump win the 2024 election?"},
            {"question": "Will it rain in NYC tomorrow?"},
            {"question": "Will Bitcoin stay above $68k for 1h?"},
        ]

    def test_full_match_both_words(self, universe):
        result = filter_markets_by_key(universe, "bitcoin-1h")
        assert len(result) == 2
        for m in result:
            assert "bitcoin" in m["question"].lower()
            assert "1h" in m["question"].lower()

    def test_underscore_separator(self, universe):
        result = filter_markets_by_key(universe, "bitcoin_1h")
        assert len(result) == 2

    def test_whitespace_separator(self, universe):
        result = filter_markets_by_key(universe, "bitcoin 1h")
        assert len(result) == 2

    def test_partial_match_when_no_full_match(self, universe):
        # No question contains BOTH "ethereum" and "trump", so we get the
        # partial-match union of those individual words.
        result = filter_markets_by_key(universe, "ethereum-trump")
        questions = [m["question"].lower() for m in result]
        assert any("ethereum" in q for q in questions)
        assert any("trump" in q for q in questions)

    def test_fallback_when_no_match(self, universe):
        # Nothing matches "xyzabc" anywhere, so we get the first fallback_limit.
        result = filter_markets_by_key(universe, "xyzabc", fallback_limit=3)
        assert len(result) == 3
        assert result == universe[:3]

    def test_general_returns_fallback(self, universe):
        result = filter_markets_by_key(universe, "general", fallback_limit=2)
        assert result == universe[:2]

    def test_empty_key_returns_fallback(self, universe):
        result = filter_markets_by_key(universe, "", fallback_limit=2)
        assert result == universe[:2]

    def test_whitespace_only_key_returns_fallback(self, universe):
        result = filter_markets_by_key(universe, "   ", fallback_limit=2)
        assert result == universe[:2]

    def test_empty_universe(self):
        assert filter_markets_by_key([], "bitcoin") == []

    def test_empty_universe_with_general_key(self):
        assert filter_markets_by_key([], "general") == []

    def test_case_insensitive(self, universe):
        a = filter_markets_by_key(universe, "BITCOIN")
        b = filter_markets_by_key(universe, "bitcoin")
        assert len(a) == len(b)

    def test_fallback_limit_caps_result(self, universe):
        result = filter_markets_by_key(universe, "general", fallback_limit=10)
        assert len(result) == len(universe)


# ---------------------------------------------------------------------------
# fetch_active_markets — mock-data path
# ---------------------------------------------------------------------------


class TestFetchActiveMarketsMockPath:
    @pytest.mark.asyncio
    async def test_mock_mode_skips_network(self, api_config):
        # `api_config` has use_mock_data=True. We pass a real session but
        # aioresponses isn't active, so any actual HTTP call would fail.
        async with aiohttp.ClientSession() as session:
            markets = await fetch_active_markets(session, api_config)
        assert isinstance(markets, list)
        assert len(markets) >= 1
        assert "condition_id" in markets[0]


# ---------------------------------------------------------------------------
# fetch_active_markets — live HTTP code path
# ---------------------------------------------------------------------------


class TestFetchActiveMarketsLivePath:
    @pytest.mark.asyncio
    async def test_success_returns_normalized(self, api_config_live):
        payload = [
            {
                "condition_id": "live_001",
                "question": "Live test?",
                "market_slug": "live-test",
                "tokens": [
                    {"token_id": "y", "outcome": "Yes"},
                    {"token_id": "n", "outcome": "No"},
                ],
                "active": True,
                "volume": 500.0,
            }
        ]
        # Match the URL with regex so query-string params don't matter.
        pattern = re.compile(r"^https://test-gamma\.example\.com/markets.*")
        with aioresponses() as mock:
            mock.get(pattern, payload=payload)
            async with aiohttp.ClientSession() as session:
                result = await fetch_active_markets(session, api_config_live)
        assert len(result) == 1
        assert result[0]["condition_id"] == "live_001"
        assert result[0]["yes_token"] == "y"

    @pytest.mark.asyncio
    async def test_non_200_falls_back_to_mock(self, api_config_live):
        pattern = re.compile(r"^https://test-gamma\.example\.com/markets.*")
        with aioresponses() as mock:
            mock.get(pattern, status=503)
            async with aiohttp.ClientSession() as session:
                result = await fetch_active_markets(session, api_config_live)
        # Mock fallback engaged.
        assert len(result) >= 1
        assert "condition_id" in result[0]

    @pytest.mark.asyncio
    async def test_non_list_payload_falls_back_to_mock(self, api_config_live):
        pattern = re.compile(r"^https://test-gamma\.example\.com/markets.*")
        with aioresponses() as mock:
            mock.get(pattern, payload={"error": "unexpected"})
            async with aiohttp.ClientSession() as session:
                result = await fetch_active_markets(session, api_config_live)
        assert isinstance(result, list)
        assert len(result) >= 1

    @pytest.mark.asyncio
    async def test_client_error_falls_back(self, api_config_live):
        pattern = re.compile(r"^https://test-gamma\.example\.com/markets.*")
        with aioresponses() as mock:
            mock.get(pattern, exception=aiohttp.ClientError("boom"))
            async with aiohttp.ClientSession() as session:
                result = await fetch_active_markets(session, api_config_live)
        assert isinstance(result, list)
        assert len(result) >= 1

    @pytest.mark.asyncio
    async def test_timeout_falls_back(self, api_config_live):
        pattern = re.compile(r"^https://test-gamma\.example\.com/markets.*")
        with aioresponses() as mock:
            mock.get(pattern, exception=asyncio.TimeoutError())
            async with aiohttp.ClientSession() as session:
                result = await fetch_active_markets(session, api_config_live)
        assert isinstance(result, list)
        assert len(result) >= 1


# ---------------------------------------------------------------------------
# fetch_price
# ---------------------------------------------------------------------------


class TestFetchPrice:
    @pytest.mark.asyncio
    async def test_mock_mode_returns_sentinel(self, api_config):
        async with aiohttp.ClientSession() as session:
            price = await fetch_price(session, api_config, "some_token")
        assert price == -1.0

    @pytest.mark.asyncio
    async def test_empty_token_returns_sentinel(self, api_config_live):
        async with aiohttp.ClientSession() as session:
            price = await fetch_price(session, api_config_live, "")
        assert price == -1.0

    @pytest.mark.asyncio
    async def test_success_returns_mid(self, api_config_live):
        pattern = re.compile(r"^https://test-clob\.example\.com/book.*")
        payload = {
            "bids": [{"price": "0.40", "size": "100"}],
            "asks": [{"price": "0.60", "size": "100"}],
        }
        with aioresponses() as mock:
            mock.get(pattern, payload=payload)
            async with aiohttp.ClientSession() as session:
                price = await fetch_price(session, api_config_live, "tok_123")
        assert price == pytest.approx(0.50)

    @pytest.mark.asyncio
    async def test_missing_bids_uses_zero(self, api_config_live):
        pattern = re.compile(r"^https://test-clob\.example\.com/book.*")
        # No bids, no asks → mid of 0.0 and 1.0 = 0.5
        with aioresponses() as mock:
            mock.get(pattern, payload={"bids": [], "asks": []})
            async with aiohttp.ClientSession() as session:
                price = await fetch_price(session, api_config_live, "tok_123")
        assert price == pytest.approx(0.50)

    @pytest.mark.asyncio
    async def test_non_200_returns_sentinel(self, api_config_live):
        pattern = re.compile(r"^https://test-clob\.example\.com/book.*")
        with aioresponses() as mock:
            mock.get(pattern, status=500)
            async with aiohttp.ClientSession() as session:
                price = await fetch_price(session, api_config_live, "tok_123")
        assert price == -1.0

    @pytest.mark.asyncio
    async def test_client_error_returns_sentinel(self, api_config_live):
        pattern = re.compile(r"^https://test-clob\.example\.com/book.*")
        with aioresponses() as mock:
            mock.get(pattern, exception=aiohttp.ClientError("boom"))
            async with aiohttp.ClientSession() as session:
                price = await fetch_price(session, api_config_live, "tok_123")
        assert price == -1.0

    @pytest.mark.asyncio
    async def test_non_dict_payload_safe(self, api_config_live):
        pattern = re.compile(r"^https://test-clob\.example\.com/book.*")
        with aioresponses() as mock:
            mock.get(pattern, payload=["not", "a", "dict"])
            async with aiohttp.ClientSession() as session:
                price = await fetch_price(session, api_config_live, "tok_123")
        # bids=[], asks=[] → mid = 0.5
        assert price == pytest.approx(0.50)

    @pytest.mark.asyncio
    async def test_price_clamped_to_unit_interval(self, api_config_live):
        pattern = re.compile(r"^https://test-clob\.example\.com/book.*")
        # Weird payload where bid > ask shouldn't push mid out of [0,1].
        with aioresponses() as mock:
            mock.get(
                pattern,
                payload={
                    "bids": [{"price": "1.5"}],
                    "asks": [{"price": "2.0"}],
                },
            )
            async with aiohttp.ClientSession() as session:
                price = await fetch_price(session, api_config_live, "tok_123")
        assert 0.0 <= price <= 1.0


# ---------------------------------------------------------------------------
# fetch_all_prices
# ---------------------------------------------------------------------------


class TestFetchAllPrices:
    @pytest.mark.asyncio
    async def test_empty_markets_no_calls(self, api_config_live):
        async with aiohttp.ClientSession() as session:
            result = await fetch_all_prices(session, api_config_live, [])
        assert result == []

    @pytest.mark.asyncio
    async def test_updates_prices_in_place(self, api_config_live, sample_market):
        markets = [dict(sample_market)]
        # Ensure starting price is something we'll definitely overwrite.
        markets[0]["yes_price"] = 0.99
        markets[0]["no_price"] = 0.01

        pattern = re.compile(r"^https://test-clob\.example\.com/book.*")
        with aioresponses() as mock:
            mock.get(
                pattern,
                payload={"bids": [{"price": "0.30"}], "asks": [{"price": "0.30"}]},
            )
            async with aiohttp.ClientSession() as session:
                result = await fetch_all_prices(session, api_config_live, markets)
        assert result[0]["yes_price"] == pytest.approx(0.30)
        assert result[0]["no_price"] == pytest.approx(0.70)

    @pytest.mark.asyncio
    async def test_sentinel_keeps_existing_price(self, api_config_live, sample_market):
        markets = [dict(sample_market)]
        original_yes = markets[0]["yes_price"]
        original_no = markets[0]["no_price"]

        pattern = re.compile(r"^https://test-clob\.example\.com/book.*")
        with aioresponses() as mock:
            # Server error → fetch_price returns -1.0 → we keep the existing price.
            mock.get(pattern, status=500)
            async with aiohttp.ClientSession() as session:
                result = await fetch_all_prices(session, api_config_live, markets)
        assert result[0]["yes_price"] == original_yes
        assert result[0]["no_price"] == original_no

    @pytest.mark.asyncio
    async def test_skips_market_with_no_yes_token(self, api_config_live):
        markets = [
            {
                "condition_id": "c",
                "yes_token": "",
                "no_token": "",
                "yes_price": 0.5,
                "no_price": 0.5,
            }
        ]
        # No mock needed — fetch_price short-circuits on empty token.
        async with aiohttp.ClientSession() as session:
            result = await fetch_all_prices(session, api_config_live, markets)
        # Unchanged.
        assert result[0]["yes_price"] == 0.5


# ---------------------------------------------------------------------------
# fetch_market_by_key
# ---------------------------------------------------------------------------


class TestFetchMarketByKey:
    @pytest.mark.asyncio
    async def test_returns_filtered(self, api_config):
        async with aiohttp.ClientSession() as session:
            out = await fetch_market_by_key(session, api_config, "bitcoin-1h")
        assert isinstance(out, list)
        # Mock data has bitcoin-1h markets.
        for m in out:
            q = m["question"].lower()
            assert "bitcoin" in q and "1h" in q

    @pytest.mark.asyncio
    async def test_no_match_returns_fallback(self, api_config):
        async with aiohttp.ClientSession() as session:
            out = await fetch_market_by_key(session, api_config, "completelyunknownkey")
        # filter falls back to first N markets when nothing matches.
        assert isinstance(out, list)
        assert len(out) > 0


# ---------------------------------------------------------------------------
# fetch_grouped_markets
# ---------------------------------------------------------------------------


class TestFetchGroupedMarkets:
    @pytest.mark.asyncio
    async def test_empty_keys_returns_empty(self, api_config):
        async with aiohttp.ClientSession() as session:
            out = await fetch_grouped_markets(session, api_config, [])
        assert out == {}

    @pytest.mark.asyncio
    async def test_mock_mode_groups_by_key(self, api_config):
        async with aiohttp.ClientSession() as session:
            out = await fetch_grouped_markets(
                session, api_config, ["bitcoin-1h", "ethereum-price"]
            )
        assert set(out.keys()) == {"bitcoin-1h", "ethereum-price"}
        for key, data in out.items():
            assert data["error"] is False
            assert isinstance(data["markets"], list)
            assert isinstance(data["prices"], dict)
            # Prices are keyed by condition_id.
            for cid in data["prices"]:
                assert any(m["condition_id"] == cid for m in data["markets"])

    @pytest.mark.asyncio
    async def test_single_upstream_call_for_multiple_keys(self, api_config_live):
        """The fix for N+1: one Gamma fetch covers all keys."""
        gamma_pattern = re.compile(r"^https://test-gamma\.example\.com/markets.*")
        clob_pattern = re.compile(r"^https://test-clob\.example\.com/book.*")
        payload = [
            {
                "condition_id": "live_001",
                "question": "Will Bitcoin be above $70k in 1h?",
                "tokens": [
                    {"token_id": "y1", "outcome": "Yes"},
                    {"token_id": "n1", "outcome": "No"},
                ],
                "active": True,
                "volume": 500.0,
            },
            {
                "condition_id": "live_002",
                "question": "Will Ethereum price hit $4k?",
                "tokens": [
                    {"token_id": "y2", "outcome": "Yes"},
                    {"token_id": "n2", "outcome": "No"},
                ],
                "active": True,
                "volume": 500.0,
            },
        ]
        with aioresponses() as mock:
            # Single Gamma response — if the code called it twice the second
            # call would error (aioresponses pops responses by default).
            mock.get(gamma_pattern, payload=payload)
            mock.get(
                clob_pattern,
                payload={"bids": [{"price": "0.5"}], "asks": [{"price": "0.5"}]},
                repeat=True,
            )
            async with aiohttp.ClientSession() as session:
                out = await fetch_grouped_markets(
                    session,
                    api_config_live,
                    ["bitcoin-1h", "ethereum-price"],
                )
        assert set(out.keys()) == {"bitcoin-1h", "ethereum-price"}
        assert out["bitcoin-1h"]["error"] is False
        assert out["ethereum-price"]["error"] is False

    @pytest.mark.asyncio
    async def test_prices_keyed_by_condition_id(self, api_config):
        """Critical: portfolio.update_prices expects condition_id keys."""
        async with aiohttp.ClientSession() as session:
            out = await fetch_grouped_markets(session, api_config, ["bitcoin-1h"])
        key_data = out["bitcoin-1h"]
        for cid, price in key_data["prices"].items():
            assert isinstance(cid, str) and cid
            assert isinstance(price, (int, float))
            assert 0.0 <= price <= 1.0

    @pytest.mark.asyncio
    async def test_timestamp_present(self, api_config):
        from datetime import datetime, timezone

        async with aiohttp.ClientSession() as session:
            out = await fetch_grouped_markets(session, api_config, ["bitcoin-1h"])
        ts = out["bitcoin-1h"]["ts"]
        assert isinstance(ts, datetime)
        assert ts.tzinfo == timezone.utc

    @pytest.mark.asyncio
    async def test_catastrophic_failure_returns_error_dicts(
        self, api_config_live, monkeypatch
    ):
        """Catastrophic fetch failure → every key gets an error dict."""

        async def boom(*_a, **_kw):
            raise RuntimeError("catastrophic")

        monkeypatch.setattr("polymarket_api.fetch_active_markets", boom)

        async with aiohttp.ClientSession() as session:
            out = await fetch_grouped_markets(
                session, api_config_live, ["key1", "key2"]
            )

        assert set(out.keys()) == {"key1", "key2"}
        for key in out:
            assert out[key]["error"] is True
            assert out[key]["markets"] == []
            assert out[key]["prices"] == {}

    @pytest.mark.asyncio
    async def test_overlapping_keys_dedupe_pricing(self, api_config_live, monkeypatch):
        """Keys with overlapping markets should only price each market once."""

        async def fake_fetch_active(*_a, **_kw):
            return [
                {
                    "condition_id": "shared_001",
                    "question": "Bitcoin Ethereum both",
                    "market_slug": "shared",
                    "tokens": [
                        {"token_id": "y", "outcome": "Yes"},
                        {"token_id": "n", "outcome": "No"},
                    ],
                    "active": True,
                    "volume": 100.0,
                    "yes_token": "y",
                    "no_token": "n",
                    "yes_price": 0.5,
                    "no_price": 0.5,
                }
            ]

        # Track how many markets get priced.
        seen = []

        async def fake_fetch_all_prices(_session, _cfg, markets):
            seen.extend(m["condition_id"] for m in markets)
            return markets

        monkeypatch.setattr("polymarket_api.fetch_active_markets", fake_fetch_active)
        monkeypatch.setattr("polymarket_api.fetch_all_prices", fake_fetch_all_prices)

        async with aiohttp.ClientSession() as session:
            await fetch_grouped_markets(
                session, api_config_live, ["bitcoin", "ethereum"]
            )

        # shared_001 should appear in markets_to_price exactly once even though
        # it matches both "bitcoin" and "ethereum".
        assert seen.count("shared_001") == 1
