# Nifty F&O Signal Workstation — Architecture Deep Dive

## Overview

A hybrid **Multi-Agent LLM + Deterministic Risk Engine** workstation for Nifty 50 Index Options (NSE F&O), built with Python and Streamlit.

The system follows a strict **"AI proposes, Deterministic Math disposes"** design:
- **Live Intraday Feed:** Angel One SmartAPI (TOTP 2FA auto-login, 20-hour local ScripMaster cache with O(1) in-memory token lookup, 5m/15m candles, option chain LTP/OI/IV/volume).
- **Macro & Institutional Context:** Global indices, Crude Oil, Dollar Index, and India VIX (`yfinance`), NSE FII/DII institutional net flows, and curated Indian financial news (`NewsAPI`).
- **Dual-Mode AI Orchestration:**
  - **Scanning Mode:** Runs parallel `technical_agent` and `fundamental_agent` specialists via `ThreadPoolExecutor`, feeding structured reports + Black-Scholes Greek-enriched affordable strikes into `trade_agent` (`TRADE | WAIT | NO_TRADE`).
  - **Position Management Mode:** Routes active positions to `position_agent` (`HOLD | WAIT | TRAIL | PARTIAL_EXIT | EXIT`).
- **Deterministic 7-Layer Risk Engine:** Overrides LLM math with exact `-15% SL / +30% Target` (1:2 R:R), enforces budget & Indian F&O cost checks, per-trade risk caps, daily loss lockouts, consecutive-loss circuit breakers, post-exit cooldowns, and option volume liquidity vetoes.
- **Virtual Paper Broker & Live-Readiness Gate:** Full simulated execution (`paper_trading.py`) with auto trailing stop-loss, partial profit booking, net-of-tax P&L accounting, equity curve analytics (`performance.py`), and a 5-point readiness gate before considering live capital.

---

## Tech Stack

| Layer | Technology |
|---|---|
| UI / Workstation | Streamlit |
| Live NSE F&O Data | Angel One SmartAPI (`smartapi-python`, `pyotp`) |
| Global Macro Cues | `yfinance` (US indices, Crude, DXY, India VIX — daily context only) |
| Institutional Flows & News | NSE India FII/DII API + `NewsAPI` (`requests`) |
| LLM Inference | Together AI (`together` SDK — configurable model) |
| Options Greeks | Black-Scholes via `mibian` + `scipy` (with moneyness fallback) |
| Data & Timezone | `pandas`, `numpy`, `pytz` (`Asia/Kolkata` IST canonical) |
| Persistence | JSON (`paper_portfolio.json`, `daily_loss.json`) + CSV (`signals.csv`) |
| Testing & CI | `unittest` / `pytest` + GitHub Actions |

---

## System Data Flow

```mermaid
flowchart TD
    U([User clicks Refresh & Analyse]) --> A[angel_auth.py\nTOTP 2FA Session Cache]

    subgraph DATA ["Stage 1 — Multi-Source Market & Macro Ingestion"]
        direction LR
        B[market_data.py\nSpot · Option Chain · OI Delta\nPCR · Max Pain · O-1 Token Index]
        C[candle_analysis.py\n5m & 15m Candles · RSI · EMA\nVolume-Confirmed Patterns]
        D[global_data.py\nUS Markets · Crude · DXY · VIX]
        E[fii_dii_data.py + news_fetcher.py\nInstitutional Flows & Headlines]
    end

    A --> B
    A --> C
    B --> POS_CHECK{Open Paper\nPosition?}
    C --> POS_CHECK
    D --> POS_CHECK
    E --> POS_CHECK

    POS_CHECK -->|Yes: Update MTM & Auto SL/Target| PM[agents/position_agent.py\nHOLD · TRAIL · PARTIAL_EXIT · EXIT]
    POS_CHECK -->|No: Scanning Mode| DESK

    subgraph DESK ["Stage 2 — Parallel Multi-Agent Analyst Desk"]
        direction LR
        T[agents/technical_agent.py\nPrice Action · OI · Trigger Zones]
        F[agents/fundamental_agent.py\nMacro · VIX · FII/DII · News]
        S[agents/trade_agent.py\nGreeks Pre-Filter + Synthesis\nTRADE · WAIT · NO_TRADE]
        T --> S
        F --> S
    end

    S --> RISK

    subgraph RISK ["Stage 3 — Deterministic Risk Gatekeeper (risk_manager.py)"]
        R[1. Hard -15% SL / +30% Target Override\n2. Post-Exit Cooldown Check\n3. Budget + Brokerage/STT/GST Check\n4. Max Risk per Trade Cap\n5. Daily Loss Hard Lockout\n6. 2-Loss Circuit Breaker\n7. Option Volume Liquidity Veto]
    end

    RISK -->|Approved TRADE| EXEC[paper_trading.py + signal_logger.py\nVirtual Fill · Trailing SL · CSV Journal]
    RISK -->|Blocked / WAIT / NO_TRADE| UI[app.py Dashboard\nDecision · Paper P&L · Performance]
    PM --> UI
    EXEC --> UI
```

---

## Key Engineering Decisions

| Decision | Engineering Rationale |
|---|---|
| **Angel One exclusively for NSE intraday** | `yfinance` NSE feeds carry a 15-minute delay, which invalidates 5-minute option momentum setups. |
| **20h ScripMaster cache + O(1) hash index** | Replaces 50+ rate-limited `searchScrip` HTTP calls per refresh with one cached download and microsecond dictionary lookups. |
| **Greeks & budget pre-screening before LLM** | `trade_agent.py` enriches strikes with Delta/Theta/IV and filters out unaffordable/illiquid contracts *before* prompting, preventing hallucinated or out-of-budget strikes. |
| **Deterministic math override** | `risk_manager.py` overwrites LLM entry bands, stop-loss (`-15%`), and target (`+30%`) using `cost_calculator.py` so arithmetic never depends on token generation. |
| **Full Indian F&O cost modeling** | Deducts flat brokerage (entry + exit), sell-side STT (`0.0625%`), NSE exchange fees, `18%` GST, and `0.5` INR/side slippage on every simulated trade. |
| **Canonical IST (`Asia/Kolkata`) clock** | Market-hours gates, session reliability windows, Tuesday weekly expiry math, and daily loss resets work identically on local laptops and UTC cloud runners. |
