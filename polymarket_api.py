"""
Polymarket API client.

Public CLOB + Gamma endpoints. Read endpoints are unauthenticated; an
optional API key is forwarded as a bearer header for any future authenticated
calls. Falls back to deterministic mock data when USE_MOCK_DATA=true or
when the live API is unreachable.

Performance: `fetch_grouped_markets` fetches the full active-market list
ONCE per cycle and filters it for each target_market key, instead of issuing
N requests for N keys.
"""

from __future__ import annotations

import asyncio
import copy
import logging
import random
from datetime import datetime, timezone
from typing import Any

import aiohttp

from config import APIConfig

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Deterministic mock data (seedable for tests)
# ---------------------------------------------------------------------------

_MOCK_RNG = random.Random()  # standalone Random instance — doesn't affect global state

_MOCK_MARKETS: list[dict[str, Any]] = [
    {
        "condition_id": "mock_btc_1h_001",
        "question": "Will Bitcoin be above $70,000 at 1h close?",
        "market_slug": "bitcoin-1h-70k",
        "tokens": [
            {"token_id": "yes_btc1h_001", "outcome": "Yes"},
            {"token_id": "no_btc1h_001", "outcome": "No"},
        ],
        "end_date_iso": "",
        "active": True,
        "volume": 125_000.0,
        "yes_token": "yes_btc1h_001",
        "no_token": "no_btc1h_001",
        "yes_price": 0.62,
        "no_price": 0.38,
    },
    {
        "condition_id": "mock_btc_1h_002",
        "question": "Will Bitcoin stay above $68,000 for the next 1h?",
        "market_slug": "bitcoin-1h-68k",
        "tokens": [
            {"token_id": "yes_btc1h_002", "outcome": "Yes"},
            {"token_id": "no_btc1h_002", "outcome": "No"},
        ],
        "end_date_iso": "",
        "active": True,
        "volume": 88_400.0,
        "yes_token": "yes_btc1h_002",
        "no_token": "no_btc1h_002",
        "yes_price": 0.71,
        "no_price": 0.29,
    },
    {
        "condition_id": "mock_trump_001",
        "question": "Will Trump win the 2024 presidential election?",
        "market_slug": "trump-election-2024",
        "tokens": [
            {"token_id": "yes_trump_001", "outcome": "Yes"},
            {"token_id": "no_trump_001", "outcome": "No"},
        ],
        "end_date_iso": "",
        "active": True,
        "volume": 950_000.0,
        "yes_token": "yes_trump_001",
        "no_token": "no_trump_001",
        "yes_price": 0.54,
        "no_price": 0.46,
    },
    {
        "condition_id": "mock_eth_001",
        "question": "Will Ethereum price exceed $4,000 today?",
        "market_slug": "ethereum-price-4k",
        "tokens": [
            {"token_id": "yes_eth_001", "outcome": "Yes"},
            {"token_id": "no_eth_001", "outcome": "No"},
        ],
        "end_date_iso": "",
        "active": True,
        "volume": 210_000.0,
        "yes_token": "yes_eth_001",
        "no_token": "no_eth_001",
        "yes_price": 0.40,
        "no_price": 0.60,
    },
    {
        "condition_id": "mock_general_001",
        "question": "Will it rain in New York City tomorrow?",
        "market_slug": "nyc-rain-tomorrow",
        "tokens": [
            {"token_id": "yes_gen_001", "outcome": "Yes"},
            {"token_id": "no_gen_001", "outcome": "No"},
        ],
        "end_date_iso": "",
        "active": True,
        "volume": 45_000.0,
        "yes_token": "yes_gen_001",
        "no_token": "no_gen_001",
        "yes_price": 0.30,
        "no_price": 0.70,
    },
]


def _jitter_price(price: float, jitter: float = 0.03) -> float:
    """Apply bounded noise so mock prices appear to update."""
    delta = _MOCK_RNG.uniform(-jitter, jitter)
    return round(max(0.01, min(0.99, price + delta)), 4)


def get_mock_markets(seed: int | None = None) -> list[dict[str, Any]]:
    """Return a fresh copy of mock markets with jittered prices.

    Pass `seed` for deterministic output (used in tests).
    """
    if seed is not None:
        _MOCK_RNG.seed(seed)
    markets = copy.deepcopy(_MOCK_MARKETS)
    for m in markets:
        m["yes_price"] = _jitter_price(m["yes_price"])
        m["no_price"] = round(1.0 - m["yes_price"], 4)
    return markets


# ---------------------------------------------------------------------------
# Live API helpers
# ---------------------------------------------------------------------------


def _build_headers(api_config: APIConfig) -> dict[str, str]:
    headers = {"Accept": "application/json", "User-Agent": "polymarket-forward-tester/1.0"}
    if api_config.api_key:
        headers["Authorization"] = f"Bearer {api_config.api_key}"
    return headers


async def fetch_active_markets(
    session: aiohttp.ClientSession,
    api_config: APIConfig,
) -> list[dict[str, Any]]:
    """Fetch active markets from Gamma API. Falls back to mock data on failure."""
    if api_config.use_mock_data:
        return get_mock_markets()

    url = f"{api_config.gamma_url.rstrip('/')}/markets"
    params = {"active": "true", "closed": "false", "limit": 100}
    timeout = aiohttp.ClientTimeout(total=api_config.timeout_s)

    try:
        async with session.get(
            url, params=params, timeout=timeout, headers=_build_headers(api_config)
        ) as resp:
            if resp.status != 200:
                logger.warning("Gamma API returned %s — using mock data", resp.status)
                return get_mock_markets()
            data = await resp.json()
            if not isinstance(data, list):
                logger.warning("Gamma API returned non-list payload — using mock data")
                return get_mock_markets()
            return _normalize_markets(data)
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        logger.warning("Gamma API error: %s — using mock data", exc)
    except Exception as exc:  # pragma: no cover - defensive
        logger.exception("Unexpected error fetching markets: %s", exc)

    return get_mock_markets()


def _normalize_markets(raw_markets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Coerce Gamma API response into our internal market schema."""
    markets: list[dict[str, Any]] = []
    for m in raw_markets:
        if not isinstance(m, dict):
            continue
        tokens = m.get("tokens", []) or []
        yes_tok = tokens[0].get("token_id", "") if len(tokens) > 0 and isinstance(tokens[0], dict) else ""
        no_tok = tokens[1].get("token_id", "") if len(tokens) > 1 and isinstance(tokens[1], dict) else ""

        try:
            volume = float(m.get("volume", 0) or 0)
        except (TypeError, ValueError):
            volume = 0.0

        markets.append(
            {
                "condition_id": m.get("condition_id", "") or m.get("id", ""),
                "question": m.get("question", ""),
                "market_slug": m.get("market_slug", ""),
                "tokens": tokens,
                "end_date_iso": m.get("end_date_iso", ""),
                "active": bool(m.get("active", True)),
                "volume": volume,
                "yes_token": yes_tok,
                "no_token": no_tok,
                "yes_price": 0.50,
                "no_price": 0.50,
            }
        )
    return markets


async def fetch_price(
    session: aiohttp.ClientSession,
    api_config: APIConfig,
    token_id: str,
) -> float:
    """Fetch mid-price for a single token. Returns -1.0 on failure."""
    if not token_id or api_config.use_mock_data:
        return -1.0

    url = f"{api_config.clob_url.rstrip('/')}/book"
    params = {"token_id": token_id}
    timeout = aiohttp.ClientTimeout(total=api_config.timeout_s)

    try:
        async with session.get(
            url, params=params, timeout=timeout, headers=_build_headers(api_config)
        ) as resp:
            if resp.status != 200:
                return -1.0
            book = await resp.json()
            bids = book.get("bids", []) if isinstance(book, dict) else []
            asks = book.get("asks", []) if isinstance(book, dict) else []
            best_bid = float(bids[0]["price"]) if bids and isinstance(bids[0], dict) else 0.0
            best_ask = float(asks[0]["price"]) if asks and isinstance(asks[0], dict) else 1.0
            mid = (best_bid + best_ask) / 2
            return round(max(0.0, min(1.0, mid)), 4)
    except (aiohttp.ClientError, asyncio.TimeoutError, KeyError, ValueError, TypeError) as exc:
        logger.debug("fetch_price failed for token %s: %s", token_id, exc)
    return -1.0


async def fetch_all_prices(
    session: aiohttp.ClientSession,
    api_config: APIConfig,
    markets: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Attach live prices to each market dict (in place) and return the list."""
    if not markets:
        return markets

    tasks = [fetch_price(session, api_config, m.get("yes_token", "")) for m in markets]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for m, p in zip(markets, results):
        if isinstance(p, (int, float)) and p >= 0:
            m["yes_price"] = float(p)
            m["no_price"] = round(1.0 - float(p), 4)
        # else: keep existing/mock price
    return markets


def filter_markets_by_key(
    markets: list[dict[str, Any]],
    market_key: str,
    fallback_limit: int = 5,
) -> list[dict[str, Any]]:
    """
    Filter a market list by a user-defined key string.

    Matching rules (in order):
    1. ALL tokens of the key (split on '-', '_', whitespace) appear in question.
    2. ANY token of the key appears in question (partial match).
    3. Fallback: first `fallback_limit` markets (so strategies still run).
    """
    key_lower = market_key.lower().strip()
    if not key_lower or key_lower == "general":
        return markets[:fallback_limit] if markets else []

    parts = [p for p in key_lower.replace("-", " ").replace("_", " ").split() if p]
    if not parts:
        return markets[:fallback_limit] if markets else []

    full = [m for m in markets if all(part in m.get("question", "").lower() for part in parts)]
    if full:
        return full

    partial = [m for m in markets if any(part in m.get("question", "").lower() for part in parts)]
    if partial:
        return partial

    return markets[:fallback_limit] if markets else []


async def fetch_market_by_key(
    session: aiohttp.ClientSession,
    api_config: APIConfig,
    market_key: str,
) -> list[dict[str, Any]]:
    """Convenience: fetch active markets and filter by key. Avoid in loops —
    prefer `fetch_grouped_markets` which fetches once for all keys."""
    all_markets = await fetch_active_markets(session, api_config)
    return filter_markets_by_key(all_markets, market_key)


async def fetch_grouped_markets(
    session: aiohttp.ClientSession,
    api_config: APIConfig,
    unique_keys: list[str],
) -> dict[str, dict[str, Any]]:
    """
    Fetch the universe of active markets ONCE, then filter for each key and
    enrich with prices. Returns:

        {key: {'markets': [...], 'prices': {condition_id: yes_price},
               'ts': datetime, 'error': bool}}

    Prices are keyed by `condition_id` (matching Position.market_id) so the
    portfolio's `update_prices` can look them up directly.
    """
    if not unique_keys:
        return {}

    market_data: dict[str, dict[str, Any]] = {}
    now = datetime.now(timezone.utc)

    try:
        all_markets = await fetch_active_markets(session, api_config)
    except Exception as exc:  # pragma: no cover - defensive
        logger.exception("Catastrophic fetch failure: %s", exc)
        return {
            key: {"markets": [], "prices": {}, "ts": now, "error": True}
            for key in unique_keys
        }

    # Filter + dedupe markets we actually need to price
    grouped_raw: dict[str, list[dict[str, Any]]] = {}
    seen_condition_ids: set[str] = set()
    markets_to_price: list[dict[str, Any]] = []

    for key in unique_keys:
        filtered = filter_markets_by_key(all_markets, key)
        grouped_raw[key] = filtered
        for m in filtered:
            cid = m.get("condition_id", "")
            if cid and cid not in seen_condition_ids:
                seen_condition_ids.add(cid)
                markets_to_price.append(m)

    # Single price-fetch batch for all unique markets
    try:
        await fetch_all_prices(session, api_config, markets_to_price)
    except Exception as exc:  # pragma: no cover - defensive
        logger.exception("Price enrichment failed: %s", exc)

    # Build the result. `filter_markets_by_key` returned references into
    # `all_markets`, so price updates above are already reflected.
    for key, markets in grouped_raw.items():
        market_data[key] = {
            "markets": markets,
            "prices": {
                m["condition_id"]: m["yes_price"]
                for m in markets
                if m.get("condition_id")
            },
            "ts": now,
            "error": False,
        }

    return market_data
