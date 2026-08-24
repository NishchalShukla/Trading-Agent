# Nifty F&O Trading Agent v3 — Architecture Deep Dive

## Project Overview

A fully autonomous **Nifty 50 F&O signal workstation** built on Python + Streamlit. It connects to Angel One SmartAPI for live market data, orchestrates three LLM-powered AI agents in parallel using `asyncio`, runs a deterministic risk engine to validate signals, and presents everything through an interactive dashboard.

The system is explicitly **signal-only** (no auto-execution). It generates trade recommendations that the human trader acts on manually.

---

## Tech Stack

| Layer | Technology |
|---|---|
| UI / Dashboard | Streamlit |
| Broker API | Angel One SmartAPI (`smartapi-python`) |
| Global Market Data | yfinance (US indices, VIX, crude only) |
| News | NewsAPI (`requests`) |
| AI / LLM | Together AI — `openai/gpt-oss-120b` |
| Options Greeks | `mibian` library |
| Data Processing | `pandas`, `numpy` |
| OTP Auth | `pyotp` (TOTP) |
| Async Orchestration | `asyncio` + `concurrent.futures` |
| Persistence | CSV files + JSON files in `data/` |

---

## Directory Structure

```
nifty-trading-agent-v3/
│
├── app.py                  ← Entry point — Streamlit dashboard
├── config.py               ← All keys, constants, settings (single source of truth)
│
├── agents/                 ← The three LLM analyst agents
│   ├── technical_agent.py  ← AI #1: Chart, RSI, EMA, OI, candle patterns
│   ├── fundamental_agent.py← AI #2: Macro, VIX, FII/DII, news
│   └── research_agent.py   ← AI #3 (senior): Synthesises both, picks trade
│
├── ai_signal.py            ← Async orchestrator — runs agents #1 & #2 in parallel
│
├── market_data.py          ← Live Nifty data from Angel One (spot, option chain, OI, PCR)
├── candle_analysis.py      ← RSI, EMA, support/resistance, patterns from Angel One candles
├── global_data.py          ← US markets, crude, dollar index, VIX from yfinance
├── news_fetcher.py         ← Headlines from NewsAPI
├── fii_dii_data.py         ← Institutional flow data (FII/DII net buys/sells)
│
├── risk_manager.py         ← Hard deterministic risk rules (gatekeeper before any signal)
├── cost_calculator.py      ← Brokerage, STT, exchange charges, slippage math
├── greeks_calculator.py    ← Delta, Theta, Gamma, IV via mibian
│
├── angel_auth.py           ← Angel One auto-login (TOTP + MPIN, session object)
├── signal_logger.py        ← Persists approved signals to data/signals.csv
├── backtest.py             ← Offline backtesting tool (separate from live flow)
│
├── data/
│   ├── instrument_master.json  ← Cached Angel One instrument list (~36 MB, 20hr TTL)
│   ├── signals.csv             ← Historical signal log
│   └── backtest_results.csv    ← Backtest output
│
└── logs/
    └── YYYY-MM-DD/             ← Daily log folders (15 days present)
```

---

## Full Data Flow (One "Refresh & Analyse" Cycle)

```mermaid
flowchart TD
    U([User clicks\nRefresh & Analyse]) --> A

    subgraph STEP1 ["Step 1 — Auth"]
        A[angel_auth.py\nAuto-login via TOTP]
    end

    subgraph STEP2 ["Step 2 — Parallel Data Collection"]
    
        direction LR
        B[market_data.py\nSpot · Option Chain\nOI · PCR · Max Pain]
        C[candle_analysis.py\nRSI · EMA · Patterns\n5m & 15m candles]
        D[global_data.py\nyfinance — US Mkts\nCrude · DXY · VIX]
        E[news_fetcher.py\nNewsAPI headlines]
        F[fii_dii_data.py\nFII / DII net flows]
    end

    subgraph STEP3 ["Step 3 — Async AI Analyst Desk"]
        direction LR
        G[technical_agent.py\nAI #1 — Chart bias\nOI classification\nTrigger levels]
        H[fundamental_agent.py\nAI #2 — Macro bias\nVIX · FII implication]
        I[research_agent.py\nAI #3 Senior — Combines\nboth reports, picks\nbest affordable option\n+ Trigger condition]
        G -->|parallel| J[[asyncio.gather]]
        H -->|parallel| J
        J --> I
    end

    subgraph STEP4 ["Step 4 — Risk Engine"]
        K[risk_manager.py\n① Deterministic SL/Target\n② Budget affordability\n③ Max risk 10% rule\n④ Daily loss limit\n⑤ Consecutive loss breaker\n⑥ Liquidity veto]
    end

    subgraph STEP5 ["Step 5 — Output"]
        L[app.py Dashboard\nMetrics · Reports · Signal]
        M[signal_logger.py\nCSV persistence]
    end

    A --> B
    A --> C
    B --> STEP3
    C --> STEP3
    D --> STEP3
    E --> STEP3
    F --> STEP3
    STEP3 --> K
    K -->|Approved| L
    K -->|Blocked| L
    L --> M
```

---

## Module-by-Module Architecture

### `config.py` — Configuration Hub
- **Single source of truth** — all API keys, tokens, lot sizes, risk percentages, refresh intervals
- `CONFIDENCE_ALLOCATION` dict maps High/Medium/Low → budget allocation %, used by both research_agent and cost_calculator
- `MAX_RISK_PCT = 0.10` (10% of budget), `DAILY_LOSS_LIMIT = 3000 Rs`
- Separates data sources explicitly: Angel One for all Nifty-specific live data, yfinance strictly for global indices only

---

### `angel_auth.py` — Authentication
- Auto-generates TOTP via `pyotp` from `ANGEL_TOTP_SECRET` — no manual OTP entry
- Returns a `SmartConnect` session object that is **shared** across `market_data` and `candle_analysis` within one refresh cycle (session reuse via `smart_api_session` key in the market snapshot dict)

---

### `market_data.py` — Live Market Data Hub (486 lines)
**Most complex data module.** Key responsibilities:

1. **Instrument Master Caching** — Downloads Angel One's full `~36 MB` instrument JSON once, caches to `data/instrument_master.json` with a **20-hour TTL**. Replaces per-strike `searchScrip` calls that were hitting rate limits.

2. **Option Chain Construction** — For each of `N=2` weekly expiries: fetches CE and PE LTP, OI, volume, IV for 13 strikes (6 ITM + ATM + 6 OTM). Each strike uses `getMarketData(mode="FULL")` with a 50ms delay between calls.

3. **OI Change Rate** — Stateful tracking: compares current OI snapshot vs. `st.session_state["oi_state"]` from the previous refresh. Identifies which strikes are seeing active buildup.

4. **PCR** — `sum(PE_OI) / sum(CE_OI)` across all strikes/expiries.

5. **Max Pain** — Brute-force O(n²) computation: finds strike where total option writer loss is minimized (standard Black-Scholes intuition).

6. **Liquidity Filtering** — Flags strikes with volume < 100 as illiquid.

**Returns a flat dict** with all of the above + session object for reuse.

---

### `candle_analysis.py` — Technical Indicators (334 lines)
- Fetches 5-min and 15-min candles from Angel One (NOT yfinance — explicitly annotated)
- Handles rate-limit retries: exponential backoff, up to 3 retries with 3/6/9s wait
- Calculates: **RSI(14)**, **EMA(20)**, **EMA(50)**, support/resistance (rolling high/low), trend
- **Candle patterns**: Doji, Hammer, Shooting Star, Bullish/Bearish Engulfing, Three White Soldiers, Three Black Crows — all with **volume confirmation** (pattern only valid if candle volume > 10-candle average)
- **Time-of-day context**: 5 session periods (Opening/Early/Mid/Afternoon/Closing) with reliability ratings fed to agents

---

### `ai_signal.py` — Async Agent Orchestrator (122 lines)
The most architecturally interesting file. Solves the **Streamlit + asyncio conflict**:

```
Streamlit runs its own event loop in a thread.
asyncio.get_event_loop() would collide with it.
```

**Solution**: Detects if a loop is already running. If yes → spawns a `ThreadPoolExecutor` worker thread that calls `asyncio.run()` in isolation. If no → runs `loop.run_until_complete()` directly.

**Parallelism**: Technical and Fundamental agents fire via `asyncio.create_task()` with a **1.5s stagger** (prevents Together AI rate-limiting on concurrent requests), then `asyncio.gather()` waits for both. Research agent runs sequentially after.

---

### `agents/technical_agent.py` — AI Analyst #1
- **Input**: RSI, EMA(20/50), trend 5m/15m, support/resistance, OI change summary, candle patterns, PCR, max pain, spot data
- **Output JSON**: `technical_bias`, `confidence`, `key_observation`, `support_level`, `resistance_level`, `bullish_trigger_level`, `bearish_trigger_level`, `entry_timing`
- Temperature: 0.2 (low randomness, deterministic outputs)
- LLM is instructed to **not recommend entry during consolidation**, to identify explicit breakout/breakdown trigger levels

---

### `agents/fundamental_agent.py` — AI Analyst #2
- **Input**: US markets, crude oil, dollar index, India VIX, FII/DII net flows (with Rs Cr values + bias labels), news headlines
- **Output JSON**: `fundamental_bias`, `confidence`, `key_observation`, `vix_note`, `fii_note`
- Deliberately brief prompt (max_tokens=800) for speed since it runs in parallel

---

### `agents/research_agent.py` — AI Analyst #3 (Senior / Synthesis) (235 lines)
The most complex agent. **Dual-mode**:

**Mode A — No Active Position**: Picks the single best affordable, liquid option strike. Must output `Buy CE` or `Buy PE` with an explicit `spot_trigger_level` (conditional entry). NEVER a null strike.

**Mode B — Holding a Position**: Evaluates the held trade and outputs `Hold Position`, `Tighten SL`, or `Exit Now`. Never recommends an opposite trade.

**Pre-filtering logic** (`build_affordable_chain_summary`):
- Calls `greeks_calculator.py` to enrich each chain entry with Delta, Theta, Gamma, IV
- Filters for: affordability (budget check), liquidity flag, bias alignment (CE/PE/both)
- Sorts by: current expiry first, then ATM > ITM > OTM
- Passes top 8 options to the LLM context so it picks from a pre-screened shortlist

---

### `risk_manager.py` — Deterministic Risk Gatekeeper (268 lines)
**Completely independent of AI output.** Runs 5 sequential checks, fails fast:

| Check | Rule |
|---|---|
| ① Deterministic Math | Override AI's SL/Target with exact `-15% SL, +30% Target` math |
| ② Budget Affordability | `premium × lot_size × lots + costs ≤ budget` |
| ③ Max Risk | `(entry - SL) × lots × lot_size ≤ 10% of budget` |
| ④ Daily Loss Limit | `today's recorded losses < Rs 3,000` (persisted in `data/daily_loss.json`) |
| ⑤ Consecutive Losses | Last 2 logged trades both "Wrong" → block new entries |
| ⑥ Liquidity | Strike flagged illiquid (`volume < 100`) → block |

**Expiry day warning** added as a non-blocking flag.

---

### `cost_calculator.py` — Real P&L Math
```
Total cost = brokerage × 2 (entry + exit)
           + STT on sell side (0.0625% of turnover)
           + exchange charges (0.0005% of turnover)
           + GST on brokerage + exchange (18%)
           + slippage (0.5 Rs × qty × 2 sides)
```
- `compute_deterministic_sl_target(ltp)` → enforces `-15% SL / +30% Target` (1:2 R:R)
- `determine_probe_lots(premium, lot_size, budget, confidence)` → confidence-scaled sizing capped at 10 lots

---

### `greeks_calculator.py` — Options Greeks
- Uses `mibian` library (Black-Scholes model)
- Computes Delta, Theta, Gamma, IV for each chain entry
- Fed into research_agent's affordable chain summary for smarter strike selection

---

### `signal_logger.py` — Persistence Layer
- Writes approved signals to `data/signals.csv` with timestamp, action, strike, expiry, entry, SL, target, confidence
- `get_signal_history(limit=N)` — used by risk_manager's consecutive loss check
- `calculate_accuracy()` — reads outcomes from CSV for performance tracking

---

### `app.py` — Streamlit Dashboard (271 lines)
**State management**: All computed data stored in `st.session_state` — dashboard re-renders from session state without re-fetching.

**Market hours awareness**: `is_market_open()` checks IST timezone (weekdays 9:15–15:30). Shows "🟢 LIVE SESSION" or "🌙 OVERNIGHT PREP MODE" banner.

**Sidebar controls**:
- Auto-fetch Angel balance button
- Budget input (overrides config default)
- Position Manager (No Position / Holding CE / Holding PE) with held strike + entry price

**Dashboard sections**:
1. Live metrics: Spot, PCR, Max Pain, Budget, Balance
2. Analyst Desk Reports: Tech + Fundamental side-by-side
3. Senior Research Directive: trade card with Strike, Entry Range, SL, Target, Trigger Condition
4. Global Macro Snapshot + News Headlines

**Progress bar** with 5 stages (25/40/55/70/90/100%) for UX feedback during the 30–60s refresh cycle.

---

## Key Architectural Decisions & Trade-offs

| Decision | Rationale |
|---|---|
| **Angel One for ALL Nifty data** | yfinance NSE data is 15+ min delayed — unacceptable for intraday |
| **Instrument master local cache** | Avoids `searchScrip` rate limits (50+ calls per refresh → 1 download per 20h) |
| **Parallel agents via asyncio** | Saves ~5–10s vs sequential; technical + fundamental are independent workloads |
| **1.5s stagger between parallel agents** | Together AI blocks truly simultaneous requests from same API key |
| **ThreadPoolExecutor isolation** | Prevents asyncio/Streamlit event loop collision crash |
| **Deterministic SL/Target override** | Eliminates LLM hallucinated math — hard rule: -15% SL, +30% target |
| **Research agent gets pre-filtered chain** | Prevents LLM from picking unaffordable or illiquid strikes |
| **Signal = output only, no auto-execution** | Capital protection — human in the loop for all order placement |

---

## Data Flow for Option Chain (Critical Path)

```
Angel One Instrument Master (JSON, ~36MB)
         │  cached locally, 20h TTL
         ▼
find_option_token(symbol) → token string
         │
         ▼
smart_api.getMarketData(mode="FULL", NFO:[token])
         │  returns LTP, OI, volume, IV
         ▼
get_option_chain_for_expiry()  ← 13 strikes × 2 expiries = 26 CE + 26 PE = 52 API calls
         │  with 50ms sleep between each
         ▼
filter_illiquid_strikes()  ← volume < 100 → liquid = False
         │
         ▼
enrich_chain_with_greeks()  ← mibian Black-Scholes
         │
         ▼
build_affordable_chain_summary()  ← budget filter, sort by expiry+moneyness
         │ top 8 options
         ▼
research_agent LLM prompt
```

---

## Risk Layering (Defence in Depth)

```
LLM Output (raw AI recommendation)
    │
    ▼  [Layer 1 — Deterministic Math Override]
    │   SL = entry × 0.85  |  Target = entry × 1.30
    │
    ▼  [Layer 2 — Affordability]
    │   premium × 65 × lots + all charges ≤ budget
    │
    ▼  [Layer 3 — Max Risk per Trade]
    │   (entry - SL) × 65 ≤ 10% of budget
    │
    ▼  [Layer 4 — Daily Loss Limit]
    │   today's losses < Rs 3,000
    │
    ▼  [Layer 5 — Consecutive Loss Breaker]
    │   last 2 outcomes != both "Wrong"
    │
    ▼  [Layer 6 — Liquidity Veto]
    │   option volume ≥ 100
    │
    ▼
APPROVED → Shown on Dashboard + Logged to CSV
BLOCKED  → Shown with reason, NOT logged
```

---

## Potential Improvement Areas

> [!NOTE]
> Observations based on reading the source code — not bugs, just design notes for future iteration.

1. **`candle_analysis.py` imports `yfinance` but doesn't use it** — leftover import after the migration to Angel One for candle data.

2. **`is_expiry_day()` is defined twice in `market_data.py`** (lines 130 and 407) with different logic — one checks Tuesday (line 132), one checks Thursday (line 409). The second definition (Thursday) silently overwrites the first. Nifty shifted to Tuesday expiry — the first definition is correct.

3. **`daily_loss.json` is not wired to auto-populate** — `record_loss()` exists but is never called automatically. It requires manual trigger. The daily loss limit check reads from this file, so it would always show `Rs 0` loss unless externally populated.

4. **Together AI rate-limit stagger is fixed at 1.5s** — under heavy load or API congestion this may still fail. A retry/backoff wrapper on the Together client calls would be more robust.

5. **No WebSocket live feed** — option prices are fetched point-in-time on each "Refresh" click. A WebSocket tick feed (Angel One supports it) would enable real-time price tracking between refreshes.

6. **Backtest doesn't test AI logic** — by design, the author explicitly notes this. But a prompt-replay backtester using historical data files could be built to evaluate model judgment quality over time.
