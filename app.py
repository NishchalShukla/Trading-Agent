"""
app.py
Nifty F&O Signal Workstation
Run locally with: streamlit run app.py

Key Capabilities:
  - Multi-Agent Analyst Desk (Parallel Technical + Macro/Fundamental -> Trade Synthesis)
  - Clear Scanning Decisions: TRADE / WAIT / NO_TRADE with conditional spot triggers
  - Active Position Lifecycle Management: HOLD / TRAIL / PARTIAL_EXIT / EXIT
  - Deterministic 7-Layer Risk Engine & Indian F&O Cost Accounting
  - Built-in Virtual Paper Trading Broker & Live-Readiness Performance Analytics
"""

import pandas as pd
import streamlit as st

import config
from ai_signal import _get_current_option_price, get_decision
from angel_auth import get_angel_session
from candle_analysis import get_technical_snapshot
from fii_dii_data import get_fii_dii_data
from global_data import get_global_snapshot
from market_data import get_account_balance, get_full_market_snapshot
from news_fetcher import format_news_for_prompt, get_market_news
from paper_trading import (
    close_position,
    execute_paper_trade,
    get_closed_trades,
    get_open_position,
    get_todays_paper_pnl,
    is_in_cooldown,
    partial_exit,
    update_position,
    update_stop_loss,
)
from performance import (
    calculate_metrics,
    format_metrics_for_display,
    generate_daily_pnl_summary,
    generate_equity_curve,
    paper_ready_for_live,
)
from risk_manager import validate_signal
from signal_logger import log_signal


# ── Helpers ──

def is_market_open() -> bool:
    """Check if NSE F&O session is open (09:15 AM – 03:30 PM IST, Mon–Fri)."""
    now = config.now_ist()
    if now.weekday() in (5, 6):
        return False
    market_start = now.replace(hour=9, minute=15, second=0, microsecond=0)
    market_end   = now.replace(hour=15, minute=30, second=0, microsecond=0)
    return market_start <= now <= market_end


# ── Page Config ──

st.set_page_config(
    page_title="Nifty F&O Signal Workstation",
    layout="wide",
    page_icon="📈",
)

if "oi_state" not in st.session_state:
    st.session_state["oi_state"] = {}

# ── Header ──
st.title("Nifty F&O Signal Workstation")

market_active = is_market_open()
if market_active:
    st.success("🟢 LIVE SESSION (NSE Open: 09:15 AM – 03:30 PM IST)")
else:
    st.info("🌙 OVERNIGHT PREP MODE (Market Closed)")

col_time, col_mode = st.columns([2, 1])
with col_time:
    st.caption(f"Last updated: {config.now_ist().strftime('%d %b %Y, %I:%M %p IST')}")
with col_mode:
    if config.PAPER_TRADING_MODE:
        st.caption("📝 PAPER TRADING MODE (Simulated execution — no real capital)")
    else:
        st.caption("💰 LIVE SIGNAL MODE (Manual order execution)")


# ── Tabs ──
tab_decision, tab_paper, tab_performance = st.tabs([
    "🎯 Decision Desk", "📊 Paper P&L", "📈 Performance"
])


# ── Sidebar ──
st.sidebar.header("Workstation Controls")

auto_balance = None
if st.sidebar.button("Auto-fetch Angel Balance", width="stretch"):
    with st.spinner("Connecting to Angel One..."):
        try:
            sa = get_angel_session()
            if sa:
                auto_balance = get_account_balance(sa)
                if auto_balance:
                    st.sidebar.success(f"Balance: Rs {auto_balance:,.0f}")
        except Exception:
            st.sidebar.warning("Could not fetch balance — enter manually")

budget = st.sidebar.number_input(
    "Available Capital (Rs)",
    min_value=1000,
    value=int(auto_balance) if auto_balance else config.DEFAULT_BUDGET,
    step=1000,
)

multi_agent_enabled = st.sidebar.toggle(
    "🧠 Multi-Agent Analyst Desk",
    value=config.MULTI_AGENT_MODE,
    help="Run parallel Technical & Macro specialist agents before senior trade synthesis.",
)

refresh_clicked = st.sidebar.button(
    "🔄 Refresh & Analyse",
    type="primary",
    width="stretch",
)

st.sidebar.divider()

open_pos = get_open_position()
if open_pos:
    st.sidebar.success(f"📍 HOLDING: {open_pos['strike']} {open_pos['action'].replace('BUY_', '')} {open_pos['expiry']}")
    st.sidebar.caption(f"Entry: Rs {open_pos['entry_price']} | SL: Rs {open_pos['current_sl']}")

    if st.sidebar.button("🚪 Manual Exit", width="stretch"):
        closed = close_position("MANUAL_EXIT")
        if closed:
            st.sidebar.success(f"Exited: P&L Rs {closed.get('realized_pnl_after_costs', 0)}")
            st.rerun()
else:
    st.sidebar.info("No open position")
    if is_in_cooldown():
        st.sidebar.warning(f"⏳ Cooldown active ({config.COOLDOWN_AFTER_EXIT_MIN} min)")

st.sidebar.divider()
st.sidebar.caption(f"Nifty Lot Size: {config.LOT_SIZE_NIFTY} | Paper Mode: {'ON' if config.PAPER_TRADING_MODE else 'OFF'}")
today_pnl = get_todays_paper_pnl()
pnl_color = "green" if today_pnl >= 0 else "red"
st.sidebar.markdown(f"Today's Paper P&L: :{pnl_color}[Rs {today_pnl:,.0f}]")


# ── Refresh Pipeline ──
if refresh_clicked:
    progress = st.progress(0, text="Fetching live NSE option chain...")

    with st.spinner("Fetching live market data from Angel One..."):
        market_data = get_full_market_snapshot(st.session_state["oi_state"])
        if market_data and "new_oi_state" in market_data:
            st.session_state["oi_state"] = market_data["new_oi_state"]
    progress.progress(20, text="Market snapshot ready...")

    with st.spinner("Fetching global macro cues..."):
        global_data = get_global_snapshot()
    progress.progress(35, text="Global cues ready...")

    with st.spinner("Computing multi-timeframe technical indicators..."):
        shared_session = market_data.get("smart_api_session") if market_data else None
        technical_data = get_technical_snapshot(smart_api=shared_session)
    progress.progress(50, text="Technicals computed...")

    with st.spinner("Fetching financial news & FII/DII flows..."):
        news_articles = get_market_news()
        news_text     = format_news_for_prompt(news_articles)
        fii_dii_data  = get_fii_dii_data()
    progress.progress(65, text="Macro data fetched...")

    if open_pos and market_data:
        current_price = _get_current_option_price(open_pos, market_data)
        current_spot  = market_data.get("spot_data", {}).get("spot")
        pos_update = update_position(current_price, current_spot)
        if pos_update and pos_update["status"] != "OPEN":
            st.session_state["auto_closed"] = pos_update
            open_pos = None

    with st.spinner("Running AI Decision Engine..."):
        open_pos = get_open_position()
        ai_result = get_decision(
            market_data, technical_data, global_data,
            news_text, fii_dii_data, budget,
            position=open_pos,
            multi_agent=multi_agent_enabled,
        )
    progress.progress(85, text="Validating through Risk Engine...")

    risk_result = None
    if ai_result and ai_result.get("_mode") == "scanning":
        option_chain = market_data.get("option_chain", []) if market_data else []
        is_expiry    = market_data.get("is_expiry_day", False) if market_data else False
        risk_result  = validate_signal(ai_result, budget, option_chain, is_expiry)

        if (risk_result and risk_result["approved"]
                and ai_result.get("decision") == "TRADE"
                and market_active):
            validated_signal = risk_result.get("signal", ai_result)
            spot = market_data.get("spot_data", {}).get("spot", 0)
            paper_trade = execute_paper_trade(validated_signal, spot)
            if paper_trade:
                log_signal(validated_signal, spot, trade_id=paper_trade["trade_id"])
                st.session_state["paper_trade_executed"] = paper_trade
            else:
                log_signal(validated_signal, spot)
        elif ai_result.get("decision") in ("WAIT", "NO_TRADE"):
            spot = market_data.get("spot_data", {}).get("spot", 0) if market_data else 0
            log_signal(ai_result, spot)

    progress.progress(100, text="Complete.")
    progress.empty()

    st.session_state.update({
        "market_data":    market_data,
        "global_data":    global_data,
        "technical_data": technical_data,
        "news_articles":  news_articles,
        "fii_dii_data":   fii_dii_data,
        "ai_result":      ai_result,
        "risk_result":    risk_result,
        "budget":         budget,
    })


# ══════════════════════════════════════════════════════
# TAB 1: DECISION DESK
# ══════════════════════════════════════════════════════

with tab_decision:
    if "auto_closed" in st.session_state:
        ac = st.session_state.pop("auto_closed")
        trade = ac.get("trade", {})
        status = ac.get("status", "")
        pnl = trade.get("realized_pnl_after_costs", 0)
        if status == "SL_HIT":
            st.error(f"🚨 STOP LOSS HIT — Position auto-closed. Net P&L: Rs {pnl}")
        elif status == "TARGET_HIT":
            st.success(f"🎯 TARGET HIT — Position auto-closed. Net P&L: Rs {pnl}")

    if "paper_trade_executed" in st.session_state:
        pt = st.session_state.pop("paper_trade_executed")
        st.success(
            f"📝 Paper trade executed: {pt['trade_id']} — "
            f"{pt['action']} {pt['strike']} {pt['expiry']} @ Rs {pt['entry_price']}"
        )

    if "market_data" in st.session_state and st.session_state["market_data"]:
        market_data    = st.session_state["market_data"]
        global_data    = st.session_state.get("global_data", {})
        technical_data = st.session_state.get("technical_data", {})
        ai_result      = st.session_state.get("ai_result", {})
        risk_result    = st.session_state.get("risk_result")
        news_articles  = st.session_state.get("news_articles", [])

        spot_data = market_data.get("spot_data", {})
        pcr       = market_data.get("pcr")
        max_pain  = market_data.get("max_pain")
        balance   = market_data.get("account_balance")

        m1, m2, m3, m4, m5 = st.columns(5)
        m1.metric("Nifty Spot", spot_data.get("spot", "N/A"), f"{spot_data.get('change_pct', 0)}%")
        m2.metric("PCR", pcr if pcr is not None else "N/A")
        m3.metric("Max Pain", max_pain or "N/A")
        m4.metric("Budget", f"Rs {budget:,}")
        m5.metric("Balance", f"Rs {balance:,.0f}" if balance else "—")

        st.divider()

        # Specialist Analyst Desk Reports (when Multi-Agent Mode ran)
        tech_rep = (ai_result or {}).get("_tech_report")
        fund_rep = (ai_result or {}).get("_fund_report")
        if tech_rep or fund_rep:
            with st.expander("🧠 Specialist Analyst Desk Reports (Technical & Macro)", expanded=False):
                col_t, col_f = st.columns(2)
                with col_t:
                    st.markdown("#### 📊 Technical Analyst")
                    if tech_rep:
                        st.write(f"**Bias:** {tech_rep.get('technical_bias', '—')} ({tech_rep.get('confidence', '—')})")
                        st.write(f"**Key Observation:** {tech_rep.get('key_observation', '—')}")
                        st.caption(
                            f"Support: {tech_rep.get('support_level', '—')} | "
                            f"Resistance: {tech_rep.get('resistance_level', '—')} | "
                            f"Timing: {tech_rep.get('entry_timing', '—')}"
                        )
                with col_f:
                    st.markdown("#### 🌐 Fundamental & Macro Analyst")
                    if fund_rep:
                        st.write(f"**Bias:** {fund_rep.get('fundamental_bias', '—')} ({fund_rep.get('confidence', '—')})")
                        st.write(f"**Key Observation:** {fund_rep.get('key_observation', '—')}")
                        st.caption(f"VIX: {fund_rep.get('vix_note', '—')} | Flows: {fund_rep.get('fii_note', '—')}")

        mode = ai_result.get("_mode", "scanning") if ai_result else "scanning"

        if mode == "scanning":
            decision = ai_result.get("decision", "NO_TRADE") if ai_result else "NO_TRADE"

            if decision == "TRADE":
                if risk_result and not risk_result.get("approved", False):
                    st.error("🚫 TRADE BLOCKED BY DETERMINISTIC RISK ENGINE")
                    st.warning(f"Reason: {risk_result.get('reason', 'Unknown')}")
                    st.info(f"AI proposed: {ai_result.get('action', '')} {ai_result.get('strike', '')} {ai_result.get('expiry', '')}")
                else:
                    signal = risk_result.get("signal", ai_result) if risk_result else ai_result
                    st.success("### 🟢 T R A D E")
                    st.write(f"**{signal.get('action', '')}** — {signal.get('strike', '')} {signal.get('expiry', '')}")

                    c1, c2, c3, c4 = st.columns(4)
                    c1.metric("Entry Range", f"Rs {signal.get('entry_range_low', '')} - {signal.get('entry_range_high', '')}")
                    c2.metric("Stop Loss", f"Rs {signal.get('stop_loss', '')}")
                    c3.metric("Target", f"Rs {signal.get('target', '')}")
                    c4.metric("Lots", signal.get("lots_suggested", 1))

                    st.warning(f"⚡ **TRIGGER:** {signal.get('spot_trigger', 'Execute on confirmation')}")
                    st.write(f"**Reasoning:** {signal.get('reasoning', '')}")
                    st.caption(f"Confidence: {signal.get('confidence', 'Medium')} | Moneyness: {signal.get('moneyness', '—')}")

            elif decision == "WAIT":
                st.warning("### ⏳ W A I T")
                st.write(f"**Watch Condition:** {ai_result.get('watch_condition', ai_result.get('reasoning', ''))}")
                if ai_result.get("strike"):
                    st.info(
                        f"Watchlist: {ai_result.get('strike', '')} {ai_result.get('expiry', '')} — "
                        f"Check again in {ai_result.get('check_again_in', '15 min')}"
                    )
                st.write(f"**Reasoning:** {ai_result.get('reasoning', '')}")

            else:
                st.error("### 🔴 N O   T R A D E")
                st.write(f"**Reason:** {ai_result.get('avoid_reason', ai_result.get('reasoning', 'No clear setup'))}")

        elif mode == "position":
            directive = ai_result.get("directive", "HOLD")
            pos = get_open_position()

            if pos:
                st.subheader(f"📍 Managing: {pos['strike']} {pos['action'].replace('BUY_', '')} {pos['expiry']}")
                pc1, pc2, pc3, pc4 = st.columns(4)
                pc1.metric("Entry", f"Rs {pos['entry_price']}")
                current = pos.get("current_price") or pos["entry_price"]
                pnl_pct = pos.get("unrealized_pnl_pct") or 0
                pc2.metric("Current", f"Rs {current}", f"{pnl_pct:+.1f}%")
                pc3.metric("SL", f"Rs {pos['current_sl']}")
                pc4.metric("Target", f"Rs {pos.get('target', '—')}")

            st.divider()

            if directive == "HOLD":
                st.info("### ✊ H O L D")
            elif directive == "WAIT":
                st.info("### ⏳ W A I T")
            elif directive == "TRAIL":
                st.success("### 📈 T R A I L")
                new_sl = ai_result.get("new_sl")
                if new_sl:
                    st.write(f"Recommended SL adjustment: **Rs {new_sl}**")
                    if st.button("Apply Trailing SL"):
                        updated = update_stop_loss(new_sl)
                        if updated:
                            st.success(f"Stop-loss updated to Rs {updated['current_sl']}")
                            st.rerun()
                st.write(f"**Reason:** {ai_result.get('trail_reason', '')}")
            elif directive == "PARTIAL_EXIT":
                st.warning("### 🔄 P A R T I A L   E X I T")
                st.write(f"Exit **{ai_result.get('exit_pct', 50)}%** of position")
                if st.button("Execute Partial Exit"):
                    result = partial_exit(ai_result.get("exit_pct", 50) / 100)
                    if result:
                        st.success(f"Partial exit done: Rs {result.get('realized_pnl_after_costs', 0)}")
                        st.rerun()
            elif directive == "EXIT":
                st.error("### 🚪 E X I T")
                st.write(f"**Reason:** {ai_result.get('exit_reason', ai_result.get('reasoning', ''))}")
                if st.button("Execute Exit"):
                    closed = close_position("AI_EXIT")
                    if closed:
                        st.success(f"Position closed: Net P&L Rs {closed.get('realized_pnl_after_costs', 0)}")
                        st.rerun()

            st.write(f"**AI Analysis:** {ai_result.get('reasoning', '')}")
            st.caption(f"Urgency: {ai_result.get('urgency', '—')} | Thesis: {'Intact' if ai_result.get('thesis_intact') else 'Broken'}")

        st.divider()
        col_gl, col_news = st.columns(2)
        with col_gl:
            st.subheader("Global Macro Snapshot")
            us = (global_data or {}).get("us_markets", {})
            for k, v in (us or {}).items():
                st.write(f"• **{k}**: {v.get('close')} ({v.get('change_pct')}%)")
            vix = (global_data or {}).get("india_vix", {})
            if vix:
                st.write(f"• **India VIX**: {vix.get('value')} — {vix.get('interpretation', '')}")
        with col_news:
            st.subheader("Market News")
            for a in (news_articles or [])[:5]:
                st.write(f"• {a['title']} _({a['source']})_")

    else:
        st.info("Click '🔄 Refresh & Analyse' in the sidebar to run the live signal pipeline.")


# ══════════════════════════════════════════════════════
# TAB 2: PAPER P&L
# ══════════════════════════════════════════════════════

with tab_paper:
    st.subheader("📊 Paper Trading Portfolio")

    pos = get_open_position()
    if pos:
        st.success("**Open Position**")
        oc1, oc2, oc3, oc4, oc5 = st.columns(5)
        oc1.metric("Position", f"{pos['strike']} {pos['action'].replace('BUY_', '')}")
        oc2.metric("Entry", f"Rs {pos['entry_price']}")
        current = pos.get("current_price") or pos["entry_price"]
        pnl = pos.get("unrealized_pnl", 0) or 0
        oc3.metric("Current", f"Rs {current}", f"Rs {pnl:+,.0f}")
        oc4.metric("SL / Target", f"Rs {pos['current_sl']} / Rs {pos.get('target', '—')}")
        oc5.metric("Lots", pos["lots"])
    else:
        st.info("No open position")

    st.divider()

    today_pnl = get_todays_paper_pnl()
    st.metric("Today's Net Paper P&L", f"Rs {today_pnl:+,.0f}")

    st.divider()

    st.subheader("Recent Closed Trades")
    closed = get_closed_trades(limit=20)
    if closed:
        rows = []
        for t in closed:
            rows.append({
                "ID":       t.get("trade_id", ""),
                "Action":   t.get("action", ""),
                "Strike":   t.get("strike", ""),
                "Entry":    t.get("entry_price", ""),
                "Exit":     t.get("exit_price", ""),
                "Net P&L":  t.get("realized_pnl_after_costs", ""),
                "Outcome":  t.get("outcome", ""),
                "Reason":   t.get("exit_reason", ""),
                "Duration": f"{t.get('trade_duration_min', 0):.0f}m" if t.get("trade_duration_min") else "—",
            })
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    else:
        st.info("No closed trades yet. Approved paper trades will appear here automatically.")


# ══════════════════════════════════════════════════════
# TAB 3: PERFORMANCE
# ══════════════════════════════════════════════════════

with tab_performance:
    st.subheader("📈 Trading Performance Analytics")

    closed_all = get_closed_trades(limit=500)
    metrics    = calculate_metrics(closed_all)
    display    = format_metrics_for_display(metrics)

    if metrics["total_trades"] == 0:
        st.info("No completed trades yet. Performance analytics will populate once your first paper trade closes.")
    else:
        km1, km2, km3, km4, km5 = st.columns(5)
        km1.metric("Total Trades", display["total_trades"])
        km2.metric("Win Rate", display["win_rate"])
        km3.metric("Profit Factor", display["profit_factor"])
        km4.metric("Net P&L", display["total_pnl"])
        km5.metric("Expectancy", display["expectancy"])

        st.divider()

        km6, km7, km8, km9 = st.columns(4)
        km6.metric("Avg Winner", display["avg_winner"])
        km7.metric("Avg Loser", display["avg_loser"])
        km8.metric("Max Drawdown", display["max_drawdown"])
        km9.metric("Best / Worst", f"{display['best_trade']} / {display['worst_trade']}")

        st.divider()

        eq_data = generate_equity_curve(closed_all)
        if eq_data:
            st.subheader("Equity Curve (Net of Brokerage, Taxes & Slippage)")
            df_eq = pd.DataFrame(eq_data)
            st.line_chart(df_eq.set_index("trade_num")["cumulative_pnl"], width="stretch")

        daily = generate_daily_pnl_summary(closed_all)
        if daily:
            st.subheader("Daily P&L Summary")
            st.dataframe(pd.DataFrame(daily), width="stretch", hide_index=True)

        st.divider()

        st.subheader("🔓 Live Capital Readiness Gate")
        readiness = paper_ready_for_live()

        if readiness["ready"]:
            st.success(readiness["recommendation"])
        else:
            st.warning(readiness["recommendation"])

        for item in readiness.get("criteria_met", []):
            st.write(item)
        for item in readiness.get("criteria_failed", []):
            st.write(item)
