"""
config.py
Central configuration for Nifty F&O Signal Workstation.
All credentials are loaded from environment variables (.env).
NOTE: NSE revises lot sizes periodically — verify against NSE circulars every quarter.
"""

import os
from datetime import datetime
import pytz
from dotenv import load_dotenv

load_dotenv()

# ── Timezone ──
TIMEZONE = "Asia/Kolkata"
IST = pytz.timezone(TIMEZONE)


def now_ist() -> datetime:
    """Return timezone-aware current datetime in IST (Asia/Kolkata)."""
    return datetime.now(IST)


# ── Broker & API Credentials ──
ANGEL_API_KEY       = os.getenv("ANGEL_API_KEY", "")
ANGEL_SECRET_KEY    = os.getenv("ANGEL_SECRET_KEY", "")
ANGEL_CLIENT_ID     = os.getenv("ANGEL_CLIENT_ID", "")
ANGEL_MPIN          = os.getenv("ANGEL_MPIN", "")
ANGEL_TOTP_SECRET   = os.getenv("ANGEL_TOTP_SECRET", "")

TOGETHER_API_KEY    = os.getenv("TOGETHER_API_KEY", "")
TOGETHER_MODEL      = os.getenv("TOGETHER_MODEL", "MiniMaxAI/MiniMax-M3")

NEWS_API_KEY        = os.getenv("NEWS_API_KEY", "")

# ── AI Orchestration ──
# True: Parallel Technical + Fundamental specialist agents -> Senior Trade Synthesizer
# False: Streamlined single-call Trade Agent for faster refresh
MULTI_AGENT_MODE    = os.getenv("MULTI_AGENT_MODE", "true").lower() == "true"

# ── NSE Contract Specifications ──
# Verify periodically: https://www.nseindia.com/products-services/equity-derivatives-lot-size
LOT_SIZE_NIFTY      = 65
LOT_SIZE_BANKNIFTY  = 30

# ── Trading & Risk Parameters ──
DEFAULT_BUDGET      = 15000     # INR — overridden by user input in Streamlit sidebar
DEFAULT_INSTRUMENT  = "NIFTY"   # "NIFTY" or "BANKNIFTY"
MAX_RISK_PCT        = 0.10      # 10% of budget max risk per trade — hard rule
DAILY_LOSS_LIMIT    = 3000      # INR — halts new signals once reached for the day

# ── Confidence-Scaled Capital Allocation ──
CONFIDENCE_ALLOCATION = {
    "High":   0.50,
    "Medium": 0.30,
    "Low":    0.15,
}

# ── Entry Range Slippage Buffer ──
ENTRY_SLIPPAGE_BUFFER = 2.5

# ── Angel One Exchange Tokens ──
NIFTY_TOKEN         = "99926000"
BANKNIFTY_TOKEN     = "99926009"

# ── Option Chain Settings ──
STRIKE_RANGE        = 6         # 6 ITM + ATM + 6 OTM = 13 strikes per side
NUM_EXPIRIES        = 2         # Current weekly + next weekly

# ── Candle Settings (Angel One live feed — never yfinance for NSE intraday) ──
CANDLE_INTERVAL     = "FIVE_MINUTE"
CANDLE_DURATION     = "1"

# ── Global Macro Tickers (yfinance — daily macro context only) ──
YFINANCE_TICKERS = {
    "dow":          "^DJI",
    "nasdaq":       "^IXIC",
    "sp500":        "^GSPC",
    "crude":        "CL=F",
    "dollar_index": "DX-Y.NYB",
    "india_vix":    "^INDIAVIX",
}

# ── Indian F&O Transaction Cost Assumptions ──
BROKERAGE_PER_ORDER = 20        # INR flat brokerage per order (discount broker standard)
STT_PCT_SELL        = 0.0625    # STT on option sell side (% of premium turnover)
EXCHANGE_CHARGES    = 0.0005    # NSE exchange transaction charges (% of turnover)
GST_PCT             = 0.18      # 18% GST on (brokerage + exchange charges)
SLIPPAGE_TICKS      = 0.5       # Estimated 0.5 INR slippage per side

# ── Refresh Intervals ──
AUTO_REFRESH_SECONDS   = 300
POSITION_REFRESH_SECS  = 60
SCANNING_REFRESH_SECS  = 300

# ── Paper Trading & Position Lifecycle ──
PAPER_TRADING_MODE      = True
PAPER_TRADING_START     = ""
PAPER_MIN_DAYS          = 30
PAPER_PORTFOLIO_FILE    = "data/paper_portfolio.json"

TRAILING_SL_TRIGGER     = 0.15  # Start trailing SL at +15% unrealized gain
TRAILING_SL_STEP        = 0.05  # Lock additional profit in 5% increments

PARTIAL_EXIT_PCT        = 0.50  # Exit 50% of lots at partial target
PARTIAL_EXIT_TRIGGER    = 0.20  # Trigger partial exit at +20% unrealized gain

COOLDOWN_AFTER_EXIT_MIN = 10    # Minimum minutes after exit before new entry
