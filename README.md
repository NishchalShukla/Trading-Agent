# Nifty F&O Signal Workstation 📈

[![CI](https://github.com/NishchalShukla/Trading-Agent/actions/workflows/ci.yml/badge.svg)](https://github.com/NishchalShukla/Trading-Agent/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-blue)](https://www.python.org/)
[![Streamlit](https://img.shields.io/badge/UI-Streamlit-FF4B4B)](https://streamlit.io/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

An autonomous **Multi-Agent AI + Deterministic Risk Engine** workstation for **NSE Nifty 50 Index Options (F&O)**.

Unlike generic LLM stock-chat wrappers that hallucinate price math or rely on 15-minute delayed Yahoo Finance feeds, this workstation pairs **live broker market microstructure** (Angel One SmartAPI option chains, OI buildup deltas, multi-timeframe candles, Black-Scholes Greeks, and NSE FII/DII flows) with a **parallel AI analyst desk** gated by a **strict 7-layer deterministic risk and transaction-cost engine**.

> **Human-in-the-Loop & Paper-First by Design:** The workstation never places live broker orders automatically. It includes a full virtual paper-trading broker, net-of-tax P&L accounting, and a quantitative 30-day readiness gate.

---

## ✨ Key Engineering Highlights

- **Hybrid Neuro-Symbolic Architecture ("AI Proposes, Math Disposes"):**
  - **Parallel Specialist Desk (`ai_signal.py`):** Runs a **Technical Analyst Agent** (5m/15m RSI, EMA 20/50, volume-confirmed candlestick patterns, active OI buildup, PCR, Max Pain) concurrently alongside a **Fundamental/Macro Analyst Agent** (US futures, Crude Oil, DXY, India VIX, FII/DII net institutional flows, financial news) before a **Senior Trade Agent** synthesizes a single `TRADE`, `WAIT`, or `NO_TRADE` directive.
  - **Pre-Screened Option Shortlist:** Before prompting the senior agent, `trade_agent.py` computes Black-Scholes Greeks (`Delta`, `Theta`, `Gamma`, `IV` via `mibian`) and filters the chain down to the top 8 **liquid** and **budget-affordable** strikes.
- **7-Layer Deterministic Risk Gatekeeper (`risk_manager.py`):**
  1. **Hard Math Override:** Overwrites any LLM-suggested entry/SL/target with exact `-15% Stop Loss / +30% Target` (`1:2` Risk-Reward) around live option LTP.
  2. **Post-Exit Cooldown:** Enforces a cooling-off window after exits to prevent revenge overtrading.
  3. **True Affordability Check:** Verifies `premium × lot_size × lots + round-trip taxes & slippage ≤ budget`.
  4. **Per-Trade Capital Risk Cap:** Enforces maximum loss per trade relative to account equity.
  5. **Hard Daily Loss Lockout:** Halts new signals automatically if cumulative daily losses reach the configured limit.
  6. **Consecutive Loss Circuit Breaker:** Pauses entries after 2 consecutive losing trades.
  7. **Liquidity Veto:** Blocks strikes with low contract volume (`volume < 100`) to avoid wide bid-ask slippage.
- **Production Market-Data Engineering (`market_data.py`):**
  - Automatic 2FA login via TOTP (`pyotp`) with session caching (`angel_auth.py`).
  - Local 20-hour cache of Angel One's ~36 MB `OpenAPIScripMaster.json` indexed into an **O(1) in-memory hash table**, eliminating 50+ rate-limited `searchScrip` calls per refresh.
  - Canonical `Asia/Kolkata` (IST) timezone handling across market-hours detection, Tuesday weekly expiry rollovers, and intraday session reliability windows.
- **Dual-Mode Lifecycle & Virtual Paper Broker (`paper_trading.py`, `performance.py`):**
  - Automatically switches from **Scanning Mode** to **Active Position Management Mode** (`HOLD`, `TRAIL`, `PARTIAL_EXIT`, `EXIT`) while holding a trade.
  - Models real Indian F&O charges (`cost_calculator.py`): flat brokerage, sell-side STT (`0.0625%`), NSE exchange transaction fees, `18%` GST, and entry/exit tick slippage.
  - Tracks net equity curve, win rate, profit factor, expectancy, max drawdown, and a 5-criteria **Live Capital Readiness Gate**.

---

## 🏗️ System Architecture

```mermaid
flowchart LR
    subgraph Feeds ["Live Market & Macro Feeds"]
        A1[Angel One SmartAPI\nSpot · Option Chain · 5m/15m Candles]
        A2[yfinance + NSE + NewsAPI\nUS Indices · VIX · FII/DII · Headlines]
    end

    subgraph Desk ["AI Decision Engine"]
        T[Technical Agent]
        F[Fundamental Agent]
        S[Senior Trade / Position Agent\n+ Black-Scholes Greeks Filter]
        T --> S
        F --> S
    end

    subgraph Safety ["Deterministic Gatekeeper"]
        R[7-Layer Risk Engine\n& Indian F&O Cost Math]
    end

    subgraph Execution ["Workstation & Journal"]
        P[Virtual Paper Broker\nTrailing SL & Partial Exits]
        D[Streamlit Dashboard\nDecision · Paper P&L · Analytics]
    end

    A1 --> Desk
    A2 --> Desk
    S --> R
    R --> P
    P --> D
```

For a module-by-module breakdown, see [architecture.md](architecture.md).

---

## 📂 Project Structure

```text
├── app.py                  # Streamlit workstation UI (Decision Desk, Paper P&L, Performance)
├── ai_signal.py            # Dual-mode AI orchestrator (Multi-Agent Desk & Position Manager)
├── config.py               # Central configuration, IST clock, lot sizes, risk & cost constants
├── angel_auth.py           # Automated Angel One SmartAPI TOTP 2FA session manager
├── market_data.py          # Live Nifty spot, option chain, OI change rate, PCR, Max Pain
├── candle_analysis.py      # 5m/15m candles, RSI, EMA, S/R, volume-confirmed candle patterns
├── greeks_calculator.py    # Black-Scholes Delta, Theta, Gamma, Vega via mibian
├── global_data.py          # US indices, Crude Oil, Dollar Index (DXY), India VIX
├── fii_dii_data.py         # NSE institutional FII/DII net flow parser & regime classifier
├── news_fetcher.py         # Curated Indian financial news headlines via NewsAPI
├── cost_calculator.py      # Brokerage, STT, NSE fees, GST, slippage & probe lot sizing
├── risk_manager.py         # Independent 7-layer deterministic risk validation engine
├── paper_trading.py        # Virtual broker: fills, step-up trailing SL, partial exits, cooldowns
├── performance.py          # Equity curve, drawdown, profit factor & live-readiness gate
├── signal_logger.py        # Persistent CSV trade & signal audit journal
├── backtest.py             # Offline 5-minute historical indicator & risk-rule verifier
├── agents/
│   ├── technical_agent.py  # Price action, OI buildup & breakout trigger specialist
│   ├── fundamental_agent.py# Global macro, VIX & institutional flow specialist
│   ├── trade_agent.py      # Senior trade synthesizer (TRADE / WAIT / NO_TRADE)
│   └── position_agent.py   # Active trade lifecycle manager (HOLD / TRAIL / PARTIAL_EXIT / EXIT)
├── tests/
│   └── test_trading_engine.py # Offline unit tests for math, Greeks, risk, paper broker & AI routing
└── .github/workflows/ci.yml   # Automated GitHub Actions test & syntax pipeline
```

---

## 🚀 Quickstart

### 1. Clone & Set Up Virtual Environment

```bash
git clone https://github.com/NishchalShukla/Trading-Agent.git
cd Trading-Agent

python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Configure Environment Variables

Copy `.env.example` to `.env` and populate your API keys:

```bash
cp .env.example .env
```

| Variable | Description |
|---|---|
| `ANGEL_API_KEY` | Angel One SmartAPI market/trading API key |
| `ANGEL_SECRET_KEY` | Angel One SmartAPI secret key |
| `ANGEL_CLIENT_ID` | Angel One client code |
| `ANGEL_MPIN` | 4-digit Angel One login MPIN |
| `ANGEL_TOTP_SECRET` | Base32 TOTP secret from Angel One SmartAPI 2FA setup |
| `TOGETHER_API_KEY` | Together AI API key for LLM inference |
| `TOGETHER_MODEL` | Model identifier (default: `MiniMaxAI/MiniMax-M3`) |
| `NEWS_API_KEY` | Free-tier API key from [newsapi.org](https://newsapi.org/) |

### 3. Verify Connectivity & Launch Workstation

```bash
# Optional: test Angel One TOTP login
python angel_auth.py

# Launch the interactive Streamlit workstation
streamlit run app.py
```

---

## 🧪 Running Tests & Backtests

The unit test suite runs **100% offline** (no broker or LLM credentials required) and validates transaction cost math, Black-Scholes Greeks, option chain analytics, deterministic risk overrides, virtual paper trading lifecycle, and multi-agent orchestration:

```bash
pytest -v
# or using standard library unittest:
python -m unittest discover -s tests -v
```

To run the offline historical 5-minute indicator and risk-rule backtester:

```bash
python backtest.py
```

---

## ⚠️ Financial & Regulatory Disclaimer

This software is built strictly for **educational, quantitative research, and paper-trading demonstration purposes**. It is **not** SEBI-registered investment advice, a portfolio management service, or an automated order-execution algorithm. Options trading involves substantial risk of capital loss; users are solely responsible for any financial decisions they make.

---

## 📄 License

Released under the [MIT License](LICENSE).
