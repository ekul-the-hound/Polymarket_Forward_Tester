"""
Polymarket Forward Tester — Streamlit dashboard.

Continuous 1-second polling, strategy grouping by target_market, full paper-
trading engine. All secrets / endpoint overrides come from `.env` via the
`config` module — nothing is hard-coded in source.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from datetime import datetime, timezone

import aiohttp
import pandas as pd
import plotly.express as px
import streamlit as st

from config import configure_logging, load_settings
from polymarket_api import fetch_grouped_markets
from simulator import Portfolio, Simulator
from strategies import BUILTIN_STRATEGIES, default_strategies, get_strategy_func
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
    normalize_market_key,
    trades_to_dataframe,
    validate_strategy,
)

# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="Polymarket Forward Tester",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
)

ss = st.session_state


def _init_session() -> None:
    if ss.get("initialized"):
        return

    settings = load_settings()
    configure_logging(settings.log_level)

    ss.settings = settings
    ss.strategies = settings.strategies or default_strategies()
    ss.portfolio = Portfolio(
        initial_balance=settings.app.initial_balance,
        max_position_size=settings.app.max_position_size,
        max_history_points=settings.app.max_history_points,
    )
    ss.simulator = Simulator(
        ss.portfolio, max_markets_per_key=settings.app.max_markets_per_key
    )

    ss.market_data = {}
    ss.unique_markets = get_unique_markets(ss.strategies)
    ss.strategy_funcs = {}
    ss.last_update = 0.0
    ss.cycle_results = {}
    ss.is_live = True
    ss.error_log = deque(maxlen=settings.app.max_error_log_entries)
    ss.initialized = True


_init_session()


def _rebuild_funcs() -> None:
    ss.strategy_funcs = {}
    for s in ss.strategies:
        if not isinstance(s, dict):
            continue
        func = get_strategy_func(s)
        if func:
            ss.strategy_funcs[s["name"]] = func


if not ss.strategy_funcs:
    _rebuild_funcs()


# ---------------------------------------------------------------------------
# Update cycle
# ---------------------------------------------------------------------------


async def _do_fetch(api_config, unique_keys):
    async with aiohttp.ClientSession() as session:
        return await fetch_grouped_markets(session, api_config, unique_keys)


def run_update_cycle() -> None:
    """Fetch all unique markets and run one simulation cycle."""
    settings = ss.settings
    ss.unique_markets = get_unique_markets(ss.strategies)

    if len(ss.unique_markets) > settings.app.max_unique_markets:
        ss.error_log.append(
            f"[{datetime.now(timezone.utc):%H:%M:%S}] Too many unique markets "
            f"({len(ss.unique_markets)}). Capped at {settings.app.max_unique_markets}."
        )
        ss.unique_markets = ss.unique_markets[: settings.app.max_unique_markets]

    try:
        new_data = asyncio.run(_do_fetch(settings.api, ss.unique_markets))
        ss.market_data.update(new_data)
    except Exception as exc:
        ss.error_log.append(
            f"[{datetime.now(timezone.utc):%H:%M:%S}] Fetch error: {exc}"
        )
        now = datetime.now(timezone.utc)
        for key in ss.unique_markets:
            if key not in ss.market_data:
                ss.market_data[key] = {
                    "markets": [],
                    "prices": {},
                    "ts": now,
                    "error": True,
                }

    # Drop stale keys no longer referenced by any strategy
    stale = set(ss.market_data.keys()) - set(ss.unique_markets)
    for k in stale:
        ss.market_data.pop(k, None)

    try:
        ss.cycle_results = ss.simulator.run_cycle(
            ss.strategies, ss.market_data, ss.strategy_funcs
        )
    except Exception as exc:
        ss.error_log.append(
            f"[{datetime.now(timezone.utc):%H:%M:%S}] Sim error: {exc}"
        )

    ss.last_update = time.time()


# Trigger an update if we're past the poll interval. Runs near top so the
# UI below renders fresh data on the same script pass.
poll_interval = ss.settings.app.poll_interval_s
if ss.is_live and (time.time() - ss.last_update) >= poll_interval:
    run_update_cycle()


# ---------------------------------------------------------------------------
# Sidebar — strategy management
# ---------------------------------------------------------------------------

with st.sidebar:
    st.title("📈 Strategy Manager")

    ss.is_live = st.toggle(
        "Live Polling",
        value=ss.is_live,
        help=f"Auto-refresh every {poll_interval}s when on.",
    )
    if ss.settings.api.use_mock_data:
        st.caption("🧪 Using mock data (USE_MOCK_DATA=true)")

    st.divider()
    st.subheader("Add Strategy")

    with st.form("add_strategy_form", clear_on_submit=True):
        base_choice = st.selectbox(
            "Base Strategy",
            ["Custom (params)"] + list(BUILTIN_STRATEGIES.keys()),
            help="Pick a built-in or define a custom one via params.",
        )
        new_name = st.text_input(
            "Strategy Name",
            placeholder="My Alpha Strat" if base_choice == "Custom (params)" else base_choice,
        )
        market_key = st.text_input("Target Market", placeholder="bitcoin-1h")

        col_a, col_b = st.columns(2)
        with col_a:
            threshold = st.number_input("Threshold", 0.01, 0.99, 0.50, 0.01)
        with col_b:
            size = st.number_input("Size ($)", 1.0, 500.0, 10.0, 1.0)
        side = st.selectbox("Side", ["yes", "no"])

        submitted = st.form_submit_button("➕ Add Strategy", use_container_width=True)
        if submitted:
            # If a built-in was picked, use its name; otherwise the typed name
            # (or an auto-generated one).
            final_name = (
                base_choice
                if base_choice != "Custom (params)"
                else (new_name.strip() or f"Strat_{len(ss.strategies)+1}")
            )
            new_strat = {
                "name": final_name,
                "target_market": normalize_market_key(market_key),
                "params": {"threshold": threshold, "side": side, "size": size},
                "code": None,
            }
            ok, msg = validate_strategy(new_strat)
            if not ok:
                st.error(msg)
            elif check_duplicate_name(ss.strategies, final_name):
                st.error(f"Strategy '{final_name}' already exists.")
            else:
                ss.strategies.append(new_strat)
                _rebuild_funcs()
                ss.unique_markets = get_unique_markets(ss.strategies)
                st.success(f"Added: {final_name} → {new_strat['target_market']}")

    st.divider()
    st.subheader("Active Strategies")

    for i, strat in enumerate(list(ss.strategies)):
        with st.expander(f"**{strat['name']}** → `{strat.get('target_market', 'general')}`"):
            st.json(strat.get("params", {}))
            if st.button("🗑️ Remove", key=f"remove_{i}_{strat['name']}"):
                ss.strategies.pop(i)
                _rebuild_funcs()
                ss.unique_markets = get_unique_markets(ss.strategies)
                st.rerun()

    st.divider()
    st.subheader("Export")

    st.download_button(
        "📥 Trades CSV",
        export_trades_csv(ss.portfolio.trades),
        file_name="trades.csv",
        mime="text/csv",
        use_container_width=True,
    )
    st.download_button(
        "📥 Full State JSON",
        export_state_json(
            {
                "balance": ss.portfolio.balance,
                "equity": ss.portfolio.total_equity,
                "pnl": ss.portfolio.total_pnl,
                "win_rate": ss.portfolio.win_rate,
            },
            ss.strategies,
            ss.market_data,
        ),
        file_name="forward_test_state.json",
        mime="application/json",
        use_container_width=True,
    )

    if ss.error_log:
        st.divider()
        with st.expander("⚠️ Error Log", expanded=False):
            for err in list(ss.error_log)[-20:]:
                st.text(err)


# ---------------------------------------------------------------------------
# Main dashboard
# ---------------------------------------------------------------------------

st.title("Polymarket Forward Tester")

status_label = "🟢 LIVE" if ss.is_live else "⏸️ PAUSED"
age = data_age_seconds(ss.market_data)
age_display = "N/A" if age < 0 else f"{age:.1f}s"

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Status", status_label)
c2.metric("Unique Markets", len(ss.unique_markets))
c3.metric("Strategies", len(ss.strategies))
c4.metric("Data Age", age_display)
c5.metric("Cycles", ss.simulator.cycle_count)

st.divider()
st.subheader("Portfolio")

m1, m2, m3, m4, m5 = st.columns(5)
m1.metric("Balance", format_currency(ss.portfolio.balance))
m2.metric(
    "Equity",
    format_currency(ss.portfolio.total_equity),
    delta=format_pct(ss.portfolio.total_pnl_pct),
    delta_color=format_delta_color(ss.portfolio.total_pnl),
)
m3.metric(
    "PnL",
    format_currency(ss.portfolio.total_pnl),
    delta_color=format_delta_color(ss.portfolio.total_pnl),
)
m4.metric("Win Rate", f"{ss.portfolio.win_rate}%")
m5.metric("Trades", len(ss.portfolio.trades))

eq_df = equity_to_dataframe(ss.portfolio.equity_history)
if not eq_df.empty and "ts" in eq_df.columns:
    st.subheader("Equity Curve")
    fig_eq = px.area(
        eq_df, x="ts", y="equity", labels={"ts": "Time", "equity": "Equity ($)"}
    )
    fig_eq.update_layout(
        height=300,
        margin=dict(l=0, r=0, t=10, b=0),
        yaxis_tickprefix="$",
        xaxis_title="",
    )
    st.plotly_chart(fig_eq, use_container_width=True)

st.divider()
st.subheader("Market Data by Group")

if ss.market_data:
    keys = list(ss.market_data.keys())
    tabs = st.tabs(keys)
    for tab, key in zip(tabs, keys):
        md = ss.market_data[key]
        with tab:
            ts = md.get("ts")
            ts_str = ts.strftime("%H:%M:%S UTC") if isinstance(ts, datetime) else "—"
            has_error = bool(md.get("error", False))
            st.caption(
                f"{'❌' if has_error else '✅'} Source: **{key}** | Updated: {ts_str} "
                f"| Markets: {len(md.get('markets', []))}"
            )

            markets = md.get("markets", [])
            if markets:
                rows = [
                    {
                        "Question": (m.get("question", "") or "")[:60],
                        "YES": f"{float(m.get('yes_price', 0)):.2%}",
                        "NO": f"{float(m.get('no_price', 0)):.2%}",
                        "Volume": f"${float(m.get('volume', 0)):,.0f}",
                    }
                    for m in markets[:10]
                ]
                st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
            else:
                st.info("No markets matched this key.")
else:
    st.info("Waiting for first data fetch…")

st.divider()
st.subheader("Open Positions")

if ss.portfolio.positions:
    pos_rows = [
        {
            "Market": (pos.question or pos.market_id)[:50],
            "Side": pos.side.upper(),
            "Size": pos.size,
            "Entry": f"{pos.entry_price:.4f}",
            "Current": f"{pos.current_price:.4f}",
            "PnL": f"{pos.unrealized_pnl:+.2f}",
            "PnL %": f"{pos.pnl_pct:+.1f}%",
        }
        for pos in ss.portfolio.positions.values()
    ]
    st.dataframe(pd.DataFrame(pos_rows), use_container_width=True, hide_index=True)
else:
    st.caption("No open positions.")

st.subheader("Trade History")
trades_df = trades_to_dataframe(ss.portfolio.trades)
if not trades_df.empty:
    st.dataframe(trades_df.iloc[::-1].head(50), use_container_width=True, hide_index=True)
else:
    st.caption("No trades executed yet.")

st.divider()
st.subheader("Strategy Performance (Latest Cycle)")

if ss.cycle_results:
    items = list(ss.cycle_results.items())
    cols = st.columns(min(len(items), 4))
    for i, (sname, signals) in enumerate(items):
        col = cols[i % len(cols)]
        with col:
            buys = sum(1 for s in signals if s.get("action") == "buy")
            sells = sum(1 for s in signals if s.get("action") == "sell")
            pnl = sum(float(s.get("pnl", 0) or 0) for s in signals)
            st.metric(
                sname[:25],
                f"{buys} buy / {sells} sell",
                delta=format_currency(pnl) if pnl != 0 else None,
                delta_color=format_delta_color(pnl),
            )
else:
    st.caption("No strategy signals this cycle.")

if len(ss.portfolio.trades) > 1:
    st.subheader("Cumulative PnL by Strategy")
    tdf = pd.DataFrame(
        [
            {"ts": t.timestamp, "strategy": t.strategy, "pnl": t.pnl}
            for t in ss.portfolio.trades
        ]
    ).sort_values("ts")
    tdf["cum_pnl"] = tdf.groupby("strategy")["pnl"].cumsum()
    fig_pnl = px.line(
        tdf,
        x="ts",
        y="cum_pnl",
        color="strategy",
        labels={"ts": "Time", "cum_pnl": "Cumulative PnL ($)", "strategy": "Strategy"},
    )
    fig_pnl.update_layout(
        height=300, margin=dict(l=0, r=0, t=10, b=0), yaxis_tickprefix="$", xaxis_title=""
    )
    st.plotly_chart(fig_pnl, use_container_width=True)

st.divider()
st.caption(
    f"Polymarket Forward Tester | Cycle #{ss.simulator.cycle_count} | "
    f"Last update: {datetime.now(timezone.utc):%H:%M:%S UTC} | "
    f"Paper trading only — no real funds"
)


# ---------------------------------------------------------------------------
# Polling loop — at the END so the UI renders before we sleep+rerun
# ---------------------------------------------------------------------------

if ss.is_live:
    elapsed = time.time() - ss.last_update
    sleep_for = max(0.05, poll_interval - elapsed)
    time.sleep(sleep_for)
    st.rerun()
