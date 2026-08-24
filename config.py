"""
config.py
All API keys and settings.
Fill in your actual keys before running.
NOTE: NSE revises lot sizes periodically — check NSE circulars every 3 months.
Current lot sizes as of January 2026.
"""

import os
from dotenv import load_dotenv

load_dotenv()

ANGEL_API_KEY       = os.getenv("ANGEL_API_KEY", "")
ANGEL_SECRET_KEY    = os.getenv("ANGEL_SECRET_KEY", "")
ANGEL_CLIENT_ID     = os.getenv("ANGEL_CLIENT_ID", "")
ANGEL_MPIN          = os.getenv("ANGEL_MPIN", "")
ANGEL_TOTP_SECRET   = os.getenv("ANGEL_TOTP_SECRET", "")

TOGETHER_API_KEY    = os.getenv("TOGETHER_API_KEY", "")
TOGETHER_MODEL      = "MiniMaxAI/MiniMax-M3"

NEWS_API_KEY        = os.getenv("NEWS_API_KEY", "")

# WARNING: Check https://www.nseindia.com/products-services/equity-derivatives-lot-size
# when this file was last reviewed: June 2026
LOT_SIZE_NIFTY      = 65
LOT_SIZE_BANKNIFTY  = 30

# ── Trading settings ──
DEFAULT_BUDGET      = 15000     # rupees — overridden by user input in Streamlit
DEFAULT_INSTRUMENT  = "NIFTY"   # "NIFTY" or "BANKNIFTY"
MAX_RISK_PCT        = 0.10      # 2% of budget max per trade — hard rule
DAILY_LOSS_LIMIT    = 3000      # rupees — no more signals after this loss in a day

# ── Confidence-scaled position sizing ──
CONFIDENCE_ALLOCATION = {
    "High":   0.50,
    "Medium": 0.30,
    "Low":    0.15
}

# ── Entry range slippage buffer ──
ENTRY_SLIPPAGE_BUFFER = 2.5   

# ── Instruments and tokens ──
NIFTY_TOKEN         = "99926000"
BANKNIFTY_TOKEN     = "99926009"

# ── Option chain settings ──
# How many strikes above and below ATM to fetch per expiry
STRIKE_RANGE        = 6         # gives 6 ITM + ATM + 6 OTM = 13 strikes per side
NUM_EXPIRIES        = 2         # current weekly + next weekly

# ── Candle settings ──
# All candle data comes from Angel One — NOT yfinance (yfinance NSE data is delayed 15 min)
CANDLE_INTERVAL     = "FIVE_MINUTE"   # Angel One interval string
CANDLE_DURATION     = "1"             # days of history to fetch for technical analysis

# ── yfinance is used ONLY for these slow-moving global sources ──
# US Futures, Crude Oil, Dollar Index, India VIX
# Do NOT use yfinance for any Nifty/BankNifty spot or candle data
YFINANCE_TICKERS = {
    "dow":          "^DJI",
    "nasdaq":       "^IXIC",
    "sp500":        "^GSPC",
    "crude":        "CL=F",
    "dollar_index": "DX-Y.NYB",
    "india_vix":    "^INDIAVIX"
}

# ── Cost assumptions for cost_calculator.py ──
BROKERAGE_PER_ORDER = 20        # Rs flat brokerage per order (Zerodha/Angel One style)
STT_PCT_SELL        = 0.0625    # STT on sell side for options (% of premium)
EXCHANGE_CHARGES    = 0.0005    # NSE exchange charges % of turnover
GST_PCT             = 0.18      # GST on brokerage + exchange charges
SLIPPAGE_TICKS      = 0.5       # assume 0.5 rupee slippage on entry and exit

# ── Refresh ──
AUTO_REFRESH_SECONDS = 300      # 5 minutes

# ── Paper Trading (v4) ──
PAPER_TRADING_MODE      = True      # Must be True for first 30 days
PAPER_TRADING_START     = ""        # Set automatically on first virtual trade
PAPER_MIN_DAYS          = 30        # Minimum paper trading days before real mode unlocks
PAPER_PORTFOLIO_FILE    = "data/paper_portfolio.json"

# ── Trailing Stop Loss (v4) ──
TRAILING_SL_TRIGGER     = 0.15      # Start trailing SL after 15% unrealized gain
TRAILING_SL_STEP        = 0.05      # Move SL up by 5% increments (e.g., to breakeven, then +5%, +10%...)

# ── Partial Exit (v4) ──
PARTIAL_EXIT_PCT        = 0.50      # Exit 50% of position at first target
PARTIAL_EXIT_TRIGGER    = 0.20      # Trigger partial exit at 20% unrealized gain

# ── Position Management Refresh (v4) ──
POSITION_REFRESH_SECS   = 60       # Auto-refresh every 60s when managing a position
SCANNING_REFRESH_SECS   = 300      # Auto-refresh every 5 min when scanning for trades

# ── Cooldown (v4) ──
COOLDOWN_AFTER_EXIT_MIN = 10        # No new trades for 10 minutes after an EXIT directive
