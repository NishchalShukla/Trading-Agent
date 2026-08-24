"""
candle_analysis.py
Fetches Nifty candle data from Angel One SmartAPI (NOT yfinance — yfinance NSE data is delayed).
Calculates RSI, EMA, support/resistance, candle patterns, and multi-timeframe trend.
"""

import pandas as pd
import numpy as np
import time
from datetime import datetime, timedelta
import config
from angel_auth import get_angel_session


# def get_candles_from_angel(smart_api, interval="FIVE_MINUTE", days=1):
#     """
#     Fetch Nifty candle data from Angel One.
#     interval options: ONE_MINUTE, FIVE_MINUTE, FIFTEEN_MINUTE, ONE_HOUR, ONE_DAY
#     Returns a pandas DataFrame with columns: timestamp, open, high, low, close, volume
#     """
#     try:
#         from_date = (datetime.now() - timedelta(days=days + 1)).strftime("%Y-%m-%d %H:%M")
#         to_date   = datetime.now().strftime("%Y-%m-%d %H:%M")

#         params = {
#             "exchange":    "NSE",
#             "symboltoken": config.NIFTY_TOKEN,
#             "interval":    interval,
#             "fromdate":    from_date,
#             "todate":      to_date
#         }
#         # Small delay - avoids "exceeding access rate" when called right after
#         # the option chain fetch has already used up part of the rate limit window
#         time.sleep(0.5)
#         time.sleep(3)  # Angel One historical API rate limit - needs bigger gap
#         data = smart_api.getCandleData(params)

#         if data.get("status") is False:
#             print(f"Candle fetch error: {data.get('message')}")
#             return None

#         if data.get("status") is False:
#             print(f"Candle fetch error: {data.get('message')}")
#             return None

#         candles = data.get("data", [])

#         if not candles:
#             return None

#         df = pd.DataFrame(candles, columns=["timestamp", "open", "high", "low", "close", "volume"])
#         df["timestamp"] = pd.to_datetime(df["timestamp"])
#         df = df.sort_values("timestamp").reset_index(drop=True)

#         # Filter to market hours only 9:15 to 15:30
#         df = df[
#             (df["timestamp"].dt.time >= pd.Timestamp("09:15").time()) &
#             (df["timestamp"].dt.time <= pd.Timestamp("15:30").time())
#         ]
#         return df

#     except Exception as e:
#         print(f"Error fetching candles from Angel One: {e}")
#         return None

def get_candles_from_angel(smart_api, interval="FIVE_MINUTE", days=1, retry_count=0):
    """
    Fetch Nifty candle data from Angel One with robust rate-limit & JSON error handling.
    """
    try:
        from_date = (datetime.now() - timedelta(days=days + 1)).strftime("%Y-%m-%d %H:%M")
        to_date   = datetime.now().strftime("%Y-%m-%d %H:%M")

        params = {
            "exchange":    "NSE",
            "symboltoken": config.NIFTY_TOKEN,
            "interval":    interval,
            "fromdate":    from_date,
            "todate":      to_date
        }

        # 1.0s gap ensures rate limit bucket resets after option chain fetching
        time.sleep(1.0)
        
        try:
            data = smart_api.getCandleData(params)
        except Exception as api_err:
            # Handles raw string/HTML rate-limit responses from Angel One
            if retry_count < 3:
                wait_time = (retry_count + 1) * 3
                print(f"⚠️ Candle API rate-limited ({api_err}). Retrying in {wait_time}s (Attempt {retry_count + 1}/3)...")
                time.sleep(wait_time)
                return get_candles_from_angel(smart_api, interval, days, retry_count + 1)
            print(f"Candle API error after retries: {api_err}")
            return None

        if isinstance(data, dict) and data.get("status") is False:
            error_code = data.get("errorcode", "")
            message = data.get("message", "")
            if retry_count < 3:
                wait_time = (retry_count + 1) * 3
                print(f" Candle fetch rejected ({message}). Retrying in {wait_time}s...")
                time.sleep(wait_time)
                return get_candles_from_angel(smart_api, interval, days, retry_count + 1)
            print(f"Candle fetch error: {message}")
            return None

        candles = data.get("data", []) if isinstance(data, dict) else []

        if not candles:
            return None

        df = pd.DataFrame(candles, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df["timestamp"] = pd.to_datetime(df["timestamp"])
        df = df.sort_values("timestamp").reset_index(drop=True)

        # Filter to NSE market hours (9:15 to 15:30)
        df = df[
            (df["timestamp"].dt.time >= pd.Timestamp("09:15").time()) &
            (df["timestamp"].dt.time <= pd.Timestamp("15:30").time())
        ]
        return df

    except Exception as e:
        print(f"Error processing candles: {e}")
        return None

# ── Technical indicators ──

def calculate_rsi(close, period=14):
    """Relative Strength Index."""
    delta = close.diff()
    gain  = delta.where(delta > 0, 0).rolling(period).mean()
    loss  = (-delta.where(delta < 0, 0)).rolling(period).mean()
    rs    = gain / loss
    rsi   = 100 - (100 / (1 + rs))
    return round(float(rsi.iloc[-1]), 2) if not rsi.empty and not pd.isna(rsi.iloc[-1]) else None


def calculate_ema(close, period):
    """Exponential Moving Average."""
    ema = close.ewm(span=period, adjust=False).mean()
    return round(float(ema.iloc[-1]), 2) if not ema.empty else None


def detect_support_resistance(df, lookback=30):
    """Simple support/resistance from recent high/low."""
    if df is None or len(df) < lookback:
        return None, None
    recent = df.tail(lookback)
    return round(float(recent["low"].min()), 2), round(float(recent["high"].max()), 2)


def detect_trend(df, short=5):
    """Basic trend from last few candle closes."""
    if df is None or len(df) < short:
        return "Unknown"
    closes = df["close"].tail(short)
    change_pct = ((closes.iloc[-1] - closes.iloc[0]) / closes.iloc[0]) * 100
    if change_pct > 0.2:
        return "Bullish"
    elif change_pct < -0.2:
        return "Bearish"
    return "Sideways"


# ── Candle pattern detection ──

# ── Candle pattern detection ──

def detect_candle_patterns(df):
    """
    Detect common single-candle patterns on the last 3 candles.
    Returns list of detected pattern names — fed to technical agent.
    Updated: Added Volume Confirmation to filter out low-volume traps.
    """
    # Increased minimum check to 10 so we can calculate a 10-candle volume average
    if df is None or len(df) < 10:
        return ["Insufficient data"]

    patterns = []
    last  = df.iloc[-1]
    prev  = df.iloc[-2]
    prev2 = df.iloc[-3]

    body         = abs(last["close"] - last["open"])
    candle_range = last["high"] - last["low"]
    upper_wick   = last["high"] - max(last["open"], last["close"])
    lower_wick   = min(last["open"], last["close"]) - last["low"]

    # ── VOLUME CONFIRMATION MATH ──
    avg_vol_10 = df["volume"].tail(10).mean()
    high_volume = last["volume"] > avg_vol_10

    # Doji — body is tiny relative to range. (Indecision doesn't require high volume)
    if candle_range > 0 and body / candle_range < 0.1:
        patterns.append("Doji — indecision, wait for confirmation")

    # Hammer — long lower wick, small body, at bottom (Needs Volume)
    if (lower_wick > 2 * body and upper_wick < body
            and last["close"] < df["close"].tail(10).mean()
            and high_volume):
        patterns.append("Hammer (High Vol) — potential bullish reversal")

    # Shooting star — long upper wick, small body, at top (Needs Volume)
    if (upper_wick > 2 * body and lower_wick < body
            and last["close"] > df["close"].tail(10).mean()
            and high_volume):
        patterns.append("Shooting star (High Vol) — potential bearish reversal")

    # Bullish engulfing (Needs Volume)
    if (prev["close"] < prev["open"]
            and last["close"] > last["open"]
            and last["close"] > prev["open"]
            and last["open"] < prev["close"]
            and high_volume):
        patterns.append("Bullish engulfing (High Vol) — strong bullish signal")

    # Bearish engulfing (Needs Volume)
    if (prev["close"] > prev["open"]
            and last["close"] < last["open"]
            and last["open"] > prev["close"]
            and last["close"] < prev["open"]
            and high_volume):
        patterns.append("Bearish engulfing (High Vol) — strong bearish signal")

    # Three consecutive bullish candles (Momentum needs Volume)
    if (prev2["close"] > prev2["open"]
            and prev["close"] > prev["open"]
            and last["close"] > last["open"]
            and high_volume):
        patterns.append("Three white soldiers (High Vol) — momentum bullish")

    # Three consecutive bearish candles (Momentum needs Volume)
    if (prev2["close"] < prev2["open"]
            and prev["close"] < prev["open"]
            and last["close"] < last["open"]
            and high_volume):
        patterns.append("Three black crows (High Vol) — momentum bearish")

    return patterns if patterns else ["No strong pattern detected (or low volume)"]


# ── Time-of-day confidence weighting ──

def get_time_of_day_context():
    """
    Returns context about current session period and its reliability.
    Markets behave very differently across the day — this feeds into agent confidence.
    """
    now = datetime.now().time()

    if now < pd.Timestamp("09:30").time():
        return {
            "period":     "Opening volatility (9:15-9:30)",
            "reliability": "Low — avoid entry in first 15 minutes, fakeouts common",
            "suggested":  "Wait and observe"
        }
    elif now < pd.Timestamp("10:00").time():
        return {
            "period":     "Early session (9:30-10:00)",
            "reliability": "Medium — trend starting to establish",
            "suggested":  "Enter only on confirmed breakout with volume"
        }
    elif now < pd.Timestamp("13:30").time():
        return {
            "period":     "Mid-session (10:00-13:30)",
            "reliability": "High — most reliable signals of the day",
            "suggested":  "Best window for entering trades"
        }
    elif now < pd.Timestamp("14:30").time():
        return {
            "period":     "Afternoon lull (13:30-14:30)",
            "reliability": "Low — range-bound, low volume, choppy",
            "suggested":  "Avoid new entries unless strong catalyst"
        }
    else:
        return {
            "period":     "Closing session (14:30-15:30)",
            "reliability": "Medium — squaring off activity, can see sharp moves",
            "suggested":  "For positional exit only, not new entry"
        }


# ── Multi-timeframe snapshot ──

def get_technical_snapshot(smart_api=None):
    """
    Master function — fetches candles and returns full technical analysis.
    Covers 5-minute (intraday) and 15-minute (short-term trend) timeframes.
    """
    if smart_api is None:
        smart_api = get_angel_session()
    if smart_api is None:
        return None

    # Primary: 5-minute candles
    df_5m  = get_candles_from_angel(smart_api, interval="FIVE_MINUTE", days=2)
    time.sleep(0.5)  # reduced delay between historical calls
    df_15m = get_candles_from_angel(smart_api, interval="FIFTEEN_MINUTE", days=3)

    if df_5m is None or df_5m.empty:
        return None

    support_5m, resistance_5m   = detect_support_resistance(df_5m, lookback=30)
    support_15m, resistance_15m = detect_support_resistance(df_15m, lookback=20) if df_15m is not None else (None, None)

    last_candle = df_5m.iloc[-1]

    return {
        "current_price":      round(float(last_candle["close"]), 2),
        "rsi_5m":             calculate_rsi(df_5m["close"]),
        "ema_20_5m":          calculate_ema(df_5m["close"], 20),
        "ema_50_5m":          calculate_ema(df_5m["close"], 50),
        "trend_5m":           detect_trend(df_5m),
        "trend_15m":          detect_trend(df_15m) if df_15m is not None else "Unavailable",
        "support_5m":         support_5m,
        "resistance_5m":      resistance_5m,
        "support_15m":        support_15m,
        "resistance_15m":     resistance_15m,
        "candle_patterns":    detect_candle_patterns(df_5m),
        "time_context":       get_time_of_day_context()
    }


if __name__ == "__main__":
    snap = get_technical_snapshot()
    if snap:
        for k, v in snap.items():
            print(f"{k}: {v}")
    else:
        print("Failed — check Angel One credentials")
