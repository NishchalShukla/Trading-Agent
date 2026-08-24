"""
global_data.py
Fetches ONLY slow-moving global data via yfinance:
  - US futures (Dow, Nasdaq, S&P 500)
  - Crude oil
  - US Dollar index
  - India VIX

IMPORTANT: yfinance is NOT used for any Nifty/BankNifty live data.
NSE data from yfinance is delayed 15+ minutes — all Nifty data comes from Angel One.
"""

import yfinance as yf
from datetime import datetime
import config


def _safe_fetch(ticker_symbol, period="5d", interval="1d"):
    """Safe yfinance fetch with error handling."""
    try:
        data = yf.Ticker(ticker_symbol).history(period=period, interval=interval)
        if data.empty:
            return None
        return data
    except Exception as e:
        print(f"yfinance error for {ticker_symbol}: {e}")
        return None


def get_us_markets():
    """
    Fetch US market previous close data.
    These are daily figures — delay is acceptable here.
    """
    results = {}
    sources = {
        "Dow Jones":  config.YFINANCE_TICKERS["dow"],
        "Nasdaq":     config.YFINANCE_TICKERS["nasdaq"],
        "S&P 500":    config.YFINANCE_TICKERS["sp500"]
    }
    for name, symbol in sources.items():
        data = _safe_fetch(symbol, period="5d", interval="1d")
        if data is not None and len(data) >= 2:
            prev  = float(data["Close"].iloc[-2])
            last  = float(data["Close"].iloc[-1])
            chg   = round(((last - prev) / prev) * 100, 2)
            results[name] = {
                "close":      round(last, 2),
                "change_pct": chg,
                "direction":  "up" if chg > 0 else "down"
            }
    return results if results else None


def get_crude_oil():
    """
    Crude oil price — rising crude = cost pressure on India = mild bearish for Nifty.
    Daily data, acceptable delay.
    """
    data = _safe_fetch(config.YFINANCE_TICKERS["crude"], period="5d", interval="1d")
    if data is not None and len(data) >= 2:
        prev = float(data["Close"].iloc[-2])
        last = float(data["Close"].iloc[-1])
        chg  = round(((last - prev) / prev) * 100, 2)
        return {
            "price":      round(last, 2),
            "change_pct": chg,
            "direction":  "up" if chg > 0 else "down",
            "note":       "Rising crude = bearish for India (import cost)" if chg > 1 else ""
        }
    return None


def get_dollar_index():
    """
    Dollar Index (DXY) — strong dollar typically pressures emerging markets including India.
    Daily data, acceptable delay.
    """
    data = _safe_fetch(config.YFINANCE_TICKERS["dollar_index"], period="5d", interval="1d")
    if data is not None and len(data) >= 2:
        prev = float(data["Close"].iloc[-2])
        last = float(data["Close"].iloc[-1])
        chg  = round(((last - prev) / prev) * 100, 2)
        return {
            "value":      round(last, 2),
            "change_pct": chg,
            "direction":  "up" if chg > 0 else "down",
            "note":       "Strong dollar = FII outflows from India" if chg > 0.3 else ""
        }
    return None


def get_india_vix():
    """
    India VIX — expected volatility for Nifty.
    High VIX (>20): options expensive, wider swings expected, higher risk.
    Low VIX (<13): markets calm, smaller moves, lower premium.
    Note: yfinance India VIX can sometimes be stale — treat as directional guide only.
    """
    data = _safe_fetch(config.YFINANCE_TICKERS["india_vix"], period="5d", interval="1d")
    if data is not None and not data.empty:
        vix = round(float(data["Close"].iloc[-1]), 2)
        if vix > 20:
            interpretation = "High VIX — elevated risk, options expensive, expect big swings"
        elif vix > 15:
            interpretation = "Moderate VIX — normal conditions"
        else:
            interpretation = "Low VIX — calm market, options cheaper"
        return {
            "value":          vix,
            "interpretation": interpretation
        }
    return None


def get_global_snapshot():
    """
    Master function — returns all global cues in one dict.
    Call this once and pass the result to the fundamental agent.
    """
    return {
        "us_markets":    get_us_markets(),
        "crude_oil":     get_crude_oil(),
        "dollar_index":  get_dollar_index(),
        "india_vix":     get_india_vix(),
        "timestamp":     datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "data_note":     "Global data via yfinance (daily, acceptable delay). All live Nifty data from Angel One."
    }


if __name__ == "__main__":
    snap = get_global_snapshot()
    print("US Markets:", snap["us_markets"])
    print("Crude:", snap["crude_oil"])
    print("DXY:", snap["dollar_index"])
    print("India VIX:", snap["india_vix"])
