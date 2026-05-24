"""Shared pytest fixtures."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# Ensure project root is importable when running `pytest` from anywhere.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch):
    """Strip Polymarket env vars so tests don't depend on dev `.env` values."""
    for var in [
        "POLYMARKET_CLOB_URL",
        "POLYMARKET_GAMMA_URL",
        "POLYMARKET_API_KEY",
        "USE_MOCK_DATA",
        "API_TIMEOUT_S",
        "LOG_LEVEL",
        "INITIAL_BALANCE",
        "MAX_POSITION_SIZE",
        "POLL_INTERVAL_S",
        "MAX_UNIQUE_MARKETS",
        "MAX_MARKETS_PER_KEY",
        "MAX_HISTORY_POINTS",
    ]:
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def api_config():
    """A minimal APIConfig pointing at fake URLs with mock data ON by default."""
    from config import APIConfig

    return APIConfig(
        clob_url="https://test-clob.example.com",
        gamma_url="https://test-gamma.example.com",
        api_key="",
        timeout_s=5,
        use_mock_data=True,
    )


@pytest.fixture
def api_config_live():
    """Like `api_config` but with mock data OFF — for testing live-path code."""
    from config import APIConfig

    return APIConfig(
        clob_url="https://test-clob.example.com",
        gamma_url="https://test-gamma.example.com",
        api_key="",
        timeout_s=5,
        use_mock_data=False,
    )


@pytest.fixture
def fresh_portfolio():
    """A clean Portfolio with $1000 balance."""
    from simulator import Portfolio

    return Portfolio(initial_balance=1000.0, max_position_size=100.0)


@pytest.fixture
def sample_market():
    """A single market dict matching the internal schema."""
    return {
        "condition_id": "test_market_001",
        "question": "Will Bitcoin be above $70,000 at 1h close?",
        "market_slug": "test-btc",
        "tokens": [
            {"token_id": "yes_tok_001", "outcome": "Yes"},
            {"token_id": "no_tok_001", "outcome": "No"},
        ],
        "active": True,
        "volume": 100_000.0,
        "yes_token": "yes_tok_001",
        "no_token": "no_tok_001",
        "yes_price": 0.55,
        "no_price": 0.45,
    }


@pytest.fixture
def sample_strategies():
    """A standard set of strategies covering two unique markets."""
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
            "name": "ETH Price Swing",
            "target_market": "ethereum-price",
            "params": {"threshold": 0.50, "side": "yes", "size": 12.0},
            "code": None,
        },
    ]
