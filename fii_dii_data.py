"""
fii_dii_data.py
Fetches FII (Foreign Institutional Investor) and DII (Domestic Institutional Investor)
net buy/sell data from NSE.

Why this matters:
- Heavy FII net selling = major bearish pressure on Nifty
- Heavy FII net buying = major bullish support
- DII often buys when FII sells (domestic funds absorb selling)
- FII data is one of the most watched numbers by institutional Nifty traders

Source: NSE India bhavcopy / equity stats endpoint
Note: Same-day live FII data is provisional. Most reliable = previous day final figures.
Previous day figures are published by NSE by ~6 PM.
"""

import requests
from datetime import datetime, timedelta


NSE_FII_URL = "https://www.nseindia.com/api/fiidiiTradeReact"

HEADERS = {
    "User-Agent":       "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Accept":           "application/json, text/plain, */*",
    "Accept-Language":  "en-US,en;q=0.9",
    "Accept-Encoding":  "gzip, deflate, br",
    "Referer":          "https://www.nseindia.com/market-data/fii-dii-trade-data",
    "X-Requested-With": "XMLHttpRequest",
    "Connection":       "keep-alive",
}


def get_fii_dii_data():
    """
    Fetches latest available FII/DII net data from NSE.
    Returns previous day's final figures (most reliable).
    Falls back to a clear message if NSE blocks the request.

    NOTE: NSE rate-limits and requires session cookies.
    If this throws errors, the app continues — FII data is important but not blocking.
    """
    try:
        session = requests.Session()
        # First hit the main page to get session cookies
        session.get("https://www.nseindia.com", headers=HEADERS, timeout=8)

        response = session.get(NSE_FII_URL, headers=HEADERS, timeout=8)
        if response.status_code != 200:
            return _fallback()

        data = response.json()
        if not data:
            return _fallback()

        # NSE returns a list — take the most recent entry
        latest = data[0] if isinstance(data, list) else data

        fii_net = latest.get("fiiNetValue") or latest.get("fii_net")
        dii_net = latest.get("diiNetValue") or latest.get("dii_net")
        date    = latest.get("date") or latest.get("Date", "Previous trading day")

        fii_net = float(str(fii_net).replace(",", "")) if fii_net else None
        dii_net = float(str(dii_net).replace(",", "")) if dii_net else None

        return {
            "date":           date,
            "fii_net_cr":     round(fii_net / 10, 2) if fii_net else None,  # convert lakhs to crores
            "dii_net_cr":     round(dii_net / 10, 2) if dii_net else None,
            "fii_bias":       _interpret_flow(fii_net, "FII") if fii_net else "Unavailable",
            "dii_bias":       _interpret_flow(dii_net, "DII") if dii_net else "Unavailable",
            "combined_note":  _combined_interpretation(fii_net, dii_net),
            "source":         "NSE India — previous day final figures"
        }

    except Exception as e:
        print(f"FII/DII fetch error: {e}")
        return _fallback()


def _interpret_flow(net_value, entity):
    """Convert net value to plain language bias."""
    if net_value is None:
        return "Unavailable"
    val = net_value
    if val > 2000:
        return f"{entity} strong buyer — bullish signal"
    elif val > 500:
        return f"{entity} net buyer — mild bullish"
    elif val < -2000:
        return f"{entity} heavy seller — bearish signal"
    elif val < -500:
        return f"{entity} net seller — mild bearish"
    else:
        return f"{entity} broadly neutral"


def _combined_interpretation(fii_net, dii_net):
    """
    Combined FII + DII reading — the classic Indian market dynamic.
    FII sells, DII absorbs = support at lower levels.
    Both sell = genuine downward pressure.
    """
    if fii_net is None or dii_net is None:
        return "Combined data unavailable"
    if fii_net < -1000 and dii_net > 1000:
        return "FII selling, DII absorbing — support likely, but foreign selling pressure"
    elif fii_net < -1000 and dii_net < 0:
        return "Both FII and DII selling — genuine bearish pressure"
    elif fii_net > 1000 and dii_net > 0:
        return "Both buying — strong bullish confirmation"
    elif fii_net > 1000 and dii_net < -500:
        return "FII buying but DII booking profit — cautious bullish"
    return "Mixed institutional flow — no strong directional signal"


def _fallback():
    """Return when NSE data is unavailable."""
    return {
        "date":          "Unavailable",
        "fii_net_cr":    None,
        "dii_net_cr":    None,
        "fii_bias":      "NSE data unavailable — check manually at nseindia.com",
        "dii_bias":      "NSE data unavailable",
        "combined_note": "FII/DII data could not be fetched — manual check recommended",
        "source":        "NSE India (unavailable)"
    }


def format_for_prompt(fii_data):
    """Format FII/DII data as a clean string for AI prompt."""
    if not fii_data:
        return "FII/DII: Unavailable"
    return (
        f"FII/DII as of {fii_data.get('date')}:\n"
        f"  FII net: Rs {fii_data.get('fii_net_cr')} Cr — {fii_data.get('fii_bias')}\n"
        f"  DII net: Rs {fii_data.get('dii_net_cr')} Cr — {fii_data.get('dii_bias')}\n"
        f"  Combined: {fii_data.get('combined_note')}"
    )


if __name__ == "__main__":
    data = get_fii_dii_data()
    print(format_for_prompt(data))
