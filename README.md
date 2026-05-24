# Polymarket Forward Tester

A Streamlit-based paper-trading dashboard for forward-testing strategies on
[Polymarket](https://polymarket.com) prediction markets. Polls active markets
on a configurable interval, runs your strategies, and tracks PnL, equity, and
trade history in a virtual portfolio. **No real money is ever risked.**

---

## Features

- **Live Streamlit dashboard** with configurable polling (default: 1s).
- **Async API client** for Polymarket Gamma + CLOB endpoints, with automatic
  fallback to deterministic mock data when offline or in dev mode.
- **Paper-trading engine** with position averaging, PnL tracking, balance
  enforcement, win-rate stats, and an equity history chart.
- **6 built-in strategies** — threshold-high, threshold-low, momentum,
  mean-reversion, volume-spike, contrarian — plus support for **custom Python
  strategies** loaded from `config.yaml`.
- **Per-strategy target markets** via fuzzy keyword matching, so one strategy
  watches BTC markets while another watches ETH, all in the same cycle.
- **CSV / JSON export** of trade history and portfolio state.
- **260+ unit & integration tests** with `pytest` (async + HTTP mocked via
  `aioresponses`).

---

## Quick start

### Requirements

- Python **3.10+** (uses modern type hints and `asyncio.run`)
- Windows / macOS / Linux — the project uses `pathlib` throughout

### Installation (Windows PowerShell)

```powershell
cd C:\Users\lukeb\Code\Polymarket_forward_tester

# Optional but recommended: a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

pip install -r requirements.txt
copy .env.example .env
# Edit .env to add any secrets you have (none are required to run on mock data)
```

### Installation (macOS / Linux)

```bash
cd ~/Code/Polymarket_forward_tester
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

### Run the dashboard

```bash
streamlit run forward_tester.py
```

The dashboard opens in your browser at `http://localhost:8501`. Use the sidebar
to add or remove strategies; the main panel shows live market data, open
positions, the equity curve, and recent trades.

By default the app runs on **mock data**, so it works completely offline. To
hit the live Polymarket API, set `USE_MOCK_DATA=false` in your `.env`.

---

## Configuration

### Environment variables (`.env`)

All secrets and runtime knobs live in `.env`. A template is in `.env.example`
— copy it and edit as needed. Nothing is hard-coded in source.

| Variable | Default | What it does |
|---|---|---|
| `POLYMARKET_CLOB_URL` | `https://clob.polymarket.com` | CLOB API base URL |
| `POLYMARKET_GAMMA_URL` | `https://gamma-api.polymarket.com` | Gamma API base URL |
| `POLYMARKET_API_KEY` | *(empty)* | Optional bearer token. Public read endpoints don't need one. |
| `USE_MOCK_DATA` | `true` | When `true`, the API client returns deterministic mock data — no network calls. |
| `API_TIMEOUT_S` | `10` | Per-request HTTP timeout in seconds |
| `LOG_LEVEL` | `INFO` | One of `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `INITIAL_BALANCE` | `1000.0` | Starting virtual cash |
| `MAX_POSITION_SIZE` | `100.0` | Per-trade size cap (in shares) |
| `POLL_INTERVAL_S` | `1.0` | How often to fetch + run strategies |
| `MAX_UNIQUE_MARKETS` | `10` | Cap on distinct `target_market` keys to fetch per cycle |
| `MAX_MARKETS_PER_KEY` | `5` | Cap on markets to run per strategy per cycle |
| `MAX_HISTORY_POINTS` | `1000` | Bounded length of the equity / error history deques |

### Non-secret defaults (`config.yaml`)

Strategy definitions and other non-sensitive defaults live in `config.yaml`,
which **is** committed to source. Env vars in `.env` override these where
they overlap.

### Custom strategies

Add an entry to `config.yaml` under `strategies:` with a `code` block that
defines either `strategy(market, portfolio, market_data)` or
`run(market, portfolio, market_data)`. The function should return either
`None` / `[]` (no action) or one or more signal dicts:

```python
{"action": "buy", "side": "yes", "size": 10.0}
```

Custom code runs with a restricted set of builtins (no file or network
access), but **this is not a security boundary** — only run code you wrote
yourself. The `config.yaml` file is your own machine.

---

## Project structure

```
Polymarket_forward_tester/
├── forward_tester.py        # Streamlit dashboard (main entrypoint)
├── polymarket_api.py        # Async API client + mock data + key filtering
├── simulator.py             # Portfolio, Position, Trade, Simulator
├── strategies.py            # Built-in strategies + custom code loader
├── utils.py                 # Validation, formatting, CSV/JSON export
├── config.py                # Dotenv + YAML configuration loader
├── config.yaml              # Non-secret defaults + starter strategies
├── .env.example             # Template — copy to .env
├── .env                     # Your local secrets (gitignored)
├── .gitignore
├── pytest.ini
├── requirements.txt
└── tests/
    ├── conftest.py
    ├── test_api.py
    ├── test_config.py
    ├── test_simulator.py
    ├── test_strategies.py
    └── test_utils.py
```

---

## Testing

The project ships with a comprehensive test suite (260+ tests). Run it with:

```bash
pytest tests/
```

With coverage:

```bash
pytest tests/ --cov=. --cov-report=term-missing
```

Run a single file or class:

```bash
pytest tests/test_simulator.py::TestPosition -v
```

What's covered:

- **`test_utils.py`** — formatters, validators, key normalization, CSV/JSON
  export, dataframe conversion.
- **`test_config.py`** — env-var parsing (str/bool/float/int), YAML loading,
  env-vs-YAML precedence, malformed input safety.
- **`test_simulator.py`** — Position PnL on both YES and NO sides
  (regression for the NO-side sign-flip bug), Portfolio open/close/update
  with all validation edge cases, equity math, win rate, snapshot bounding,
  full Simulator cycle including dict-vs-list signal returns and exception
  swallowing.
- **`test_strategies.py`** — every built-in strategy across boundary
  conditions, generic threshold fallback, custom code compilation with safe
  vs. dangerous builtins (regression for the `range`-not-defined bug).
- **`test_api.py`** — deterministic mock generation, header construction,
  market normalization, key filtering, and live HTTP paths mocked via
  `aioresponses` (success, non-200, client errors, timeouts, non-list
  payloads, sentinel handling, single upstream call per cycle, dedupe).

---

## Bug-fix notes (for context)

This version includes fixes for a number of issues found in earlier
iterations. Highlights:

1. **NO-side PnL formula** — Both YES and NO positions now use
   `(current - entry) * size`, since prices for the NO side are stored as
   NO-side prices, not YES-side prices.
2. **Price-update key alignment** — `update_prices` is keyed by
   `condition_id` (matching `Position.market_id`) rather than `yes_token`,
   which was the source of "live prices not applying" bugs.
3. **Polling loop survives** — `time.sleep(...) + st.rerun()` is now at the
   **end** of the Streamlit script (not the top), which is the canonical
   pattern that survives Streamlit's rerun lifecycle.
4. **One Gamma fetch per cycle, not N** — `fetch_grouped_markets` issues
   a single upstream call and filters locally for each target key.
5. **`asyncio.get_event_loop()` deprecation** — Replaced with
   `asyncio.run()` per polling cycle.
6. **Safe-builtins map** — `range`, `len`, etc. now actually work inside
   custom strategies. Previously `getattr(dict_object, "range", None)` was
   returning `None` and silently dropping every safe builtin.
7. **Unbounded history** — `equity_history` and `error_log` use
   `collections.deque(maxlen=...)` to prevent memory growth.

---

## Disclaimer

**Paper trading only.** This project does not place real orders on Polymarket
or anywhere else. Even the "live" mode only reads public market data; it
never authenticates for write actions. Use for backtesting and education,
not as financial advice.
