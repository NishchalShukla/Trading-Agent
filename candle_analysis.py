"""
candle_analysis.py
Fetches live Nifty intraday candles from Angel One SmartAPI (5m and 15m).
Computes RSI(14), EMA(20/50), rolling support/resistance, volume-confirmed
candlestick patterns, and IST session time-of-day reliability context.
"""

import logging
import time
from datetime import timedelta

import pandas as pd

import config
from angel_auth import get_angel_session

logger = logging.getLogger(__name__)


def get_candles_from_angel(smart_api, interval="FIVE_MINUTE", days=1, retry_count=0):
    """Fetch Nifty OHLCV candles from Angel One with exponential retry backoff."""
    try:
        now = config.now_ist()
        from_date = (now - timedelta(days=days + 1)).strftime("%Y-%m-%d %H:%M")
        to_date   = now.strftime("%Y-%m-%d %H:%M")

        params = {
            "exchange":    "NSE",
            "symboltoken": config.NIFTY_TOKEN,
            "interval":    interval,
            "fromdate":    from_date,
            "todate":      to_date,
        }

        time.sleep(1.0)

        try:
            data = smart_api.getCandleData(params)
        except Exception as api_err:
            if retry_count < 3:
                wait_time = (retry_count + 1) * 3
                logger.warning("Candle API rate-limited (%s). Retrying in %ds...", api_err, wait_time)
                time.sleep(wait_time)
                return get_candles_from_angel(smart_api, interval, days, retry_count + 1)
            logger.error("Candle API error after retries: %s", api_err)
            return None

        if isinstance(data, dict) and data.get("status") is False:
            message = data.get("message", "")
            if retry_count < 3:
                wait_time = (retry_count + 1) * 3
                logger.warning("Candle fetch rejected (%s). Retrying in %ds...", message, wait_time)
                time.sleep(wait_time)
                return get_candles_from_angel(smart_api, interval, days, retry_count + 1)
            logger.error("Candle fetch error: %s", message)
            return None

        candles = data.get("data", []) if isinstance(data, dict) else []
        if not candles:
            return None

        df = pd.DataFrame(candles, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df["timestamp"] = pd.to_datetime(df["timestamp"])
        df = df.sort_values("timestamp").reset_index(drop=True)

        # Filter strictly to NSE regular trading hours (09:15–15:30 IST)
        df = df[
            (df["timestamp"].dt.time >= pd.Timestamp("09:15").time())
            & (df["timestamp"].dt.time <= pd.Timestamp("15:30").time())
        ]
        return df

    except Exception as exc:
        logger.error("Error processing candles: %s", exc)
        return None


# ── Technical Indicators ──

def calculate_rsi(close, period=14):
    """Calculate Relative Strength Index (RSI) with zero-loss guard."""
    if close is None or len(close) < period + 1:
        return None
    delta = close.diff()
    gain  = delta.where(delta > 0, 0.0).rolling(period).mean()
    loss  = (-delta.where(delta < 0, 0.0)).rolling(period).mean()

    last_gain = gain.iloc[-1]
    last_loss = loss.iloc[-1]
    if pd.isna(last_gain) or pd.isna(last_loss):
        return None
    if last_loss == 0:
        return 100.0 if last_gain > 0 else 50.0

    rs = last_gain / last_loss
    rsi = 100.0 - (100.0 / (1.0 + rs))
    return round(float(rsi), 2)


def calculate_ema(close, period):
    """Calculate Exponential Moving Average (EMA)."""
    if close is None or close.empty:
        return None
    ema = close.ewm(span=period, adjust=False).mean()
    return round(float(ema.iloc[-1]), 2) if not ema.empty else None


def detect_support_resistance(df, lookback=30):
    """Identify rolling support and resistance from recent swing lows/highs."""
    if df is None or len(df) < lookback:
        return None, None
    recent = df.tail(lookback)
    return round(float(recent["low"].min()), 2), round(float(recent["high"].max()), 2)


def detect_trend(df, short=5):
    """Classify short-term price trend over the last N candles."""
    if df is None or len(df) < short:
        return "Unknown"
    closes = df["close"].tail(short)
    change_pct = ((closes.iloc[-1] - closes.iloc[0]) / closes.iloc[0]) * 100
    if change_pct > 0.2:
        return "Bullish"
    if change_pct < -0.2:
        return "Bearish"
    return "Sideways"


# ── Volume-Confirmed Candlestick Patterns ──

def detect_candle_patterns(df):
    """
    Detect classic reversal and momentum candlestick patterns on the latest 3 bars.
    Directional patterns require volume above the 10-period average to filter fakeouts.
    """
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

    avg_vol_10  = df["volume"].tail(10).mean()
    high_volume = last["volume"] > avg_vol_10

    if candle_range > 0 and body / candle_range < 0.1:
        patterns.append("Doji — indecision, wait for confirmation")

    if (lower_wick > 2 * body and upper_wick < body
            and last["close"] < df["close"].tail(10).mean()
            and high_volume):
        patterns.append("Hammer (High Vol) — potential bullish reversal")

    if (upper_wick > 2 * body and lower_wick < body
            and last["close"] > df["close"].tail(10).mean()
            and high_volume):
        patterns.append("Shooting star (High Vol) — potential bearish reversal")

    if (prev["close"] < prev["open"]
            and last["close"] > last["open"]
            and last["close"] > prev["open"]
            and last["open"] < prev["close"]
            and high_volume):
        patterns.append("Bullish engulfing (High Vol) — strong bullish signal")

    if (prev["close"] > prev["open"]
            and last["close"] < last["open"]
            and last["open"] > prev["close"]
            and last["close"] < prev["open"]
            and high_volume):
        patterns.append("Bearish engulfing (High Vol) — strong bearish signal")

    if (prev2["close"] > prev2["open"]
            and prev["close"] > prev["open"]
            and last["close"] > last["open"]
            and high_volume):
        patterns.append("Three white soldiers (High Vol) — momentum bullish")

    if (prev2["close"] < prev2["open"]
            and prev["close"] < prev["open"]
            and last["close"] < last["open"]
            and high_volume):
        patterns.append("Three black crows (High Vol) — momentum bearish")

    return patterns if patterns else ["No strong pattern detected (or low volume)"]


# ── IST Session Time-of-Day Context ──

def get_time_of_day_context(current_time=None):
    """Return NSE session regime and signal reliability window in IST."""
    now = current_time or config.now_ist().time()

    if now < pd.Timestamp("09:30").time():
        return {
            "period":      "Opening volatility (9:15-9:30)",
            "reliability": "Low — avoid entry in first 15 minutes, fakeouts common",
            "suggested":   "Wait and observe",
        }
    if now < pd.Timestamp("10:00").time():
        return {
            "period":      "Early session (9:30-10:00)",
            "reliability": "Medium — trend starting to establish",
            "suggested":   "Enter only on confirmed breakout with volume",
        }
    if now < pd.Timestamp("13:30").time():
        return {
            "period":      "Mid-session (10:00-13:30)",
            "reliability": "High — most reliable signals of the day",
            "suggested":   "Best window for entering trades",
        }
    if now < pd.Timestamp("14:30").time():
        return {
            "period":      "Afternoon lull (13:30-14:30)",
            "reliability": "Low — range-bound, low volume, choppy",
            "suggested":   "Avoid new entries unless strong catalyst",
        }
    return {
        "period":      "Closing session (14:30-15:30)",
        "reliability": "Medium — squaring off activity, can see sharp moves",
        "suggested":   "For positional exit only, not new entry",
    }


def get_technical_snapshot(smart_api=None):
    """Fetch 5m and 15m candles and return the complete technical snapshot."""
    if smart_api is None:
        smart_api = get_angel_session()
    if smart_api is None:
        return None

    df_5m = get_candles_from_angel(smart_api, interval="FIVE_MINUTE", days=2)
    time.sleep(0.5)
    df_15m = get_candles_from_angel(smart_api, interval="FIFTEEN_MINUTE", days=3)

    if df_5m is None or df_5m.empty:
        return None

    support_5m, resistance_5m = detect_support_resistance(df_5m, lookback=30)
    support_15m, resistance_15m = (
        detect_support_resistance(df_15m, lookback=20)
        if df_15m is not None else (None, None)
    )

    last_candle = df_5m.iloc[-1]

    return {
        "current_price":   round(float(last_candle["close"]), 2),
        "rsi_5m":          calculate_rsi(df_5m["close"]),
        "ema_20_5m":       calculate_ema(df_5m["close"], 20),
        "ema_50_5m":       calculate_ema(df_5m["close"], 50),
        "trend_5m":        detect_trend(df_5m),
        "trend_15m":       detect_trend(df_15m) if df_15m is not None else "Unavailable",
        "support_5m":      support_5m,
        "resistance_5m":   resistance_5m,
        "support_15m":     support_15m,
        "resistance_15m":  resistance_15m,
        "candle_patterns": detect_candle_patterns(df_5m),
        "time_context":    get_time_of_day_context(),
    }


if __name__ == "__main__":
    snap = get_technical_snapshot()
    if snap:
        for k, v in snap.items():
            print(f"{k}: {v}")
    else:
        print("Failed — check Angel One credentials in .env")
