"""
market_data.py
Fetches live Nifty 50 F&O market data exclusively via Angel One SmartAPI:
  - Spot price & previous day OHLC
  - Multi-expiry option chains (ITM, ATM, OTM strikes)
  - Stateful Open Interest (OI) buildup / unwinding deltas
  - Put-Call Ratio (PCR), Max Pain, and volume-based liquidity flags
  - Account RMS margin balance

Design Notes:
  - Never uses yfinance for NSE intraday data (15+ min delayed).
  - Caches Angel One's ~36 MB OpenAPIScripMaster locally (20h TTL) and builds
    an O(1) hash index in memory to avoid `searchScrip` rate-limiting.
"""

import json
import logging
import os
import time
from datetime import datetime, timedelta

import requests

import config
from angel_auth import get_angel_session

logger = logging.getLogger(__name__)

INSTRUMENT_MASTER_URL  = "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"
INSTRUMENT_CACHE_FILE  = "data/instrument_master.json"
INSTRUMENT_CACHE_HOURS = 20

_instrument_cache = None
_instrument_index = None


def sanitize_symbol(symbol) -> str:
    """Strip spaces, trailing '.0', and uppercase for strict symbol matching."""
    return str(symbol).replace(" ", "").replace(".0", "").upper()


def _build_instrument_index(instruments):
    """Build an O(1) lookup dictionary keyed by sanitized NFO trading symbol."""
    index = {}
    for item in instruments:
        if item.get("exch_seg") == "NFO" and item.get("symbol"):
            index[sanitize_symbol(item["symbol"])] = {
                "token": item.get("token"),
                "symbol": item.get("symbol"),
            }
    return index


def _download_instrument_master():
    """Download Angel One's full instrument master and cache to disk."""
    logger.info("Downloading Angel One instrument master (one-time cache)...")
    response = requests.get(INSTRUMENT_MASTER_URL, timeout=60)
    response.raise_for_status()
    data = response.json()
    os.makedirs("data", exist_ok=True)
    with open(INSTRUMENT_CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump({"downloaded_at": config.now_ist().isoformat(), "instruments": data}, f)
    logger.info("Instrument master cached (%d instruments)", len(data))
    return data


def get_instrument_master():
    """
    Return the Angel One instrument list using a 20-hour local cache
    and populate the O(1) in-memory symbol index.
    """
    global _instrument_cache, _instrument_index
    if _instrument_cache is not None:
        return _instrument_cache

    if os.path.exists(INSTRUMENT_CACHE_FILE):
        try:
            with open(INSTRUMENT_CACHE_FILE, encoding="utf-8") as f:
                cached = json.load(f)
            downloaded_at = datetime.fromisoformat(cached["downloaded_at"])
            now = config.now_ist()
            if downloaded_at.tzinfo is None:
                age_hours = (now.replace(tzinfo=None) - downloaded_at).total_seconds() / 3600
            else:
                age_hours = (now - downloaded_at).total_seconds() / 3600
            if age_hours < INSTRUMENT_CACHE_HOURS:
                _instrument_cache = cached["instruments"]
                _instrument_index = _build_instrument_index(_instrument_cache)
                return _instrument_cache
        except Exception as exc:
            logger.warning("Instrument cache unreadable, re-downloading: %s", exc)

    _instrument_cache = _download_instrument_master()
    _instrument_index = _build_instrument_index(_instrument_cache)
    return _instrument_cache


def find_option_token(instrument_master, symbol_to_find):
    """Look up an NFO option token in O(1) when indexed, with linear fallback."""
    target_symbol = sanitize_symbol(symbol_to_find)

    if instrument_master is _instrument_cache and _instrument_index is not None:
        return _instrument_index.get(target_symbol)

    for item in instrument_master:
        if sanitize_symbol(item.get("symbol", "")) == target_symbol:
            return {
                "token": item.get("token"),
                "symbol": item.get("symbol"),
            }
    return None


def get_atm_strike(spot, step=50):
    """Round spot price to the nearest option strike interval."""
    return round(spot / step) * step


def get_weekly_expiries(n=2):
    """
    Return the next N weekly Nifty expiry dates in Angel One format (DDMMMYY).
    Nifty weekly contracts expire every Tuesday (weekday == 1).
    """
    expiries = []
    today = config.now_ist()
    days_ahead = (1 - today.weekday()) % 7  # 1 = Tuesday
    if days_ahead == 0 and (today.hour > 15 or (today.hour == 15 and today.minute >= 30)):
        days_ahead = 7
    for i in range(n):
        expiry_date = today + timedelta(days=days_ahead + i * 7)
        expiries.append(expiry_date.strftime("%d%b%y").upper())
    return expiries


def is_expiry_day():
    """Return True if today in IST is Tuesday (weekly Nifty expiry)."""
    return config.now_ist().weekday() == 1


# ── Spot & Previous Day OHLC ──

def get_nifty_spot(smart_api):
    """Fetch live Nifty 50 spot price from Angel One."""
    try:
        data = smart_api.ltpData("NSE", "Nifty 50", config.NIFTY_TOKEN)
        ltp = data["data"]["ltp"]
        close = data["data"]["close"]
        change_pct = round(((ltp - close) / close) * 100, 2)
        return {
            "spot": ltp,
            "prev_close": close,
            "change_pct": change_pct,
        }
    except Exception as exc:
        logger.error("Error fetching Nifty spot: %s", exc)
        return None


def get_prev_day_ohlc(smart_api, retry_count=0):
    """Fetch previous trading session OHLC for Nifty with rate-limit retry backoff."""
    try:
        now = config.now_ist()
        from_date = (now - timedelta(days=4)).strftime("%Y-%m-%d %H:%M")
        to_date   = now.strftime("%Y-%m-%d %H:%M")
        params = {
            "exchange": "NSE",
            "symboltoken": config.NIFTY_TOKEN,
            "interval": "ONE_DAY",
            "fromdate": from_date,
            "todate": to_date,
        }

        time.sleep(1.0)

        try:
            data = smart_api.getCandleData(params)
        except Exception as api_err:
            if retry_count < 2:
                time.sleep(2.0)
                return get_prev_day_ohlc(smart_api, retry_count + 1)
            logger.warning("Prev day OHLC rate-limit error: %s", api_err)
            return None

        if isinstance(data, dict) and data.get("status") is False:
            if retry_count < 2:
                time.sleep(2.0)
                return get_prev_day_ohlc(smart_api, retry_count + 1)
            logger.warning("Prev day OHLC rejected: %s", data.get("message"))
            return None

        candles = data.get("data", []) if isinstance(data, dict) else []
        if len(candles) >= 2:
            prev = candles[-2]
        elif len(candles) == 1:
            prev = candles[0]
        else:
            return None

        return {
            "prev_open":  prev[1],
            "prev_high":  prev[2],
            "prev_low":   prev[3],
            "prev_close": prev[4],
        }
    except Exception as exc:
        logger.error("Error fetching prev day OHLC: %s", exc)
        return None


# ── Option Chain Construction ──

def get_option_chain_for_expiry(smart_api, expiry, spot, atm_strike):
    """Fetch CE and PE quotes (LTP, OI, volume, IV) across strikes around ATM."""
    strike_range = config.STRIKE_RANGE
    strikes = [
        atm_strike + (i * 50)
        for i in range(-strike_range, strike_range + 1)
    ]

    chain = []
    for strike in strikes:
        distance = strike - atm_strike
        if distance < 0:
            moneyness_ce, moneyness_pe = "ITM", "OTM"
        elif distance > 0:
            moneyness_ce, moneyness_pe = "OTM", "ITM"
        else:
            moneyness_ce, moneyness_pe = "ATM", "ATM"

        ce_data = _fetch_option_ltp(smart_api, "NIFTY", expiry, strike, "CE")
        pe_data = _fetch_option_ltp(smart_api, "NIFTY", expiry, strike, "PE")

        chain.append({
            "strike":       strike,
            "expiry":       expiry,
            "moneyness_ce": moneyness_ce,
            "moneyness_pe": moneyness_pe,
            "is_atm":       strike == atm_strike,
            "ce_price":     ce_data.get("ltp")    if ce_data else None,
            "ce_oi":        ce_data.get("oi")     if ce_data else None,
            "ce_volume":    ce_data.get("volume") if ce_data else None,
            "ce_iv":        ce_data.get("iv")     if ce_data else None,
            "pe_price":     pe_data.get("ltp")    if pe_data else None,
            "pe_oi":        pe_data.get("oi")     if pe_data else None,
            "pe_volume":    pe_data.get("volume") if pe_data else None,
            "pe_iv":        pe_data.get("iv")     if pe_data else None,
        })

    return chain


def _fetch_option_ltp(smart_api, symbol, expiry, strike, option_type):
    target_symbol = f"{symbol}{expiry}{strike}{option_type}"
    try:
        instrument_master = get_instrument_master()
        found = find_option_token(instrument_master, target_symbol)
        if not found:
            logger.debug("Option token not found for %s", target_symbol)
            return {}

        token = found["token"]
        quote_data = smart_api.getMarketData(mode="FULL", exchangeTokens={"NFO": [token]})
        fetched = quote_data.get("data", {}).get("fetched", [])
        d = fetched[0] if fetched else {}

        time.sleep(0.05)  # Pacing delay to respect Angel One quote rate limits

        return {
            "ltp":    d.get("ltp"),
            "oi":     d.get("opnInterest"),
            "volume": d.get("tradeVolume") or d.get("volume"),
            "iv":     d.get("impliedVolatility"),
        }
    except Exception as exc:
        logger.warning("Quote fetch failed for %s: %s", target_symbol, exc)
        return {}


# ── Option Chain Analytics ──

def get_oi_change_rate(current_chain, previous_oi_state):
    """Compare current OI against previous refresh snapshot to detect active buildup."""
    if previous_oi_state is None:
        previous_oi_state = {}

    now = time.time()
    result = []
    new_oi_state = {}

    for item in current_chain:
        key = f"{item['expiry']}_{item['strike']}"
        prev = previous_oi_state.get(key, {})

        prev_ce_oi = prev.get("ce_oi") if prev.get("ce_oi") is not None else (item["ce_oi"] or 0)
        prev_pe_oi = prev.get("pe_oi") if prev.get("pe_oi") is not None else (item["pe_oi"] or 0)
        curr_ce_oi = item["ce_oi"] or 0
        curr_pe_oi = item["pe_oi"] or 0

        result.append({
            "strike":       item["strike"],
            "expiry":       item["expiry"],
            "ce_oi_change": curr_ce_oi - prev_ce_oi,
            "pe_oi_change": curr_pe_oi - prev_pe_oi,
        })

        new_oi_state[key] = {
            "ce_oi": item["ce_oi"],
            "pe_oi": item["pe_oi"],
            "ts":    now,
        }

    return result, new_oi_state


def calculate_pcr(option_chain):
    """Calculate Put-Call Ratio (sum PE OI / sum CE OI) across the chain."""
    total_ce = sum((s.get("ce_oi") or 0) for s in option_chain)
    total_pe = sum((s.get("pe_oi") or 0) for s in option_chain)
    if total_ce == 0:
        return None
    return round(total_pe / total_ce, 2)


def calculate_max_pain(option_chain):
    """
    Compute Max Pain strike for the nearest expiry — the strike where
    aggregate intrinsic payout by option writers is minimized.
    """
    try:
        if not option_chain:
            return None
        current_expiry = option_chain[0]["expiry"]
        strikes = sorted({
            s["strike"] for s in option_chain
            if s["expiry"] == current_expiry
        })

        min_loss = float("inf")
        max_pain_strike = None

        for test_strike in strikes:
            total_loss = 0
            for item in option_chain:
                if item["expiry"] != current_expiry:
                    continue
                ce_oi = item.get("ce_oi") or 0
                pe_oi = item.get("pe_oi") or 0
                ce_loss = max(0, test_strike - item["strike"]) * ce_oi
                pe_loss = max(0, item["strike"] - test_strike) * pe_oi
                total_loss += ce_loss + pe_loss
            if total_loss < min_loss:
                min_loss = total_loss
                max_pain_strike = test_strike

        return max_pain_strike
    except Exception as exc:
        logger.error("Max pain calculation error: %s", exc)
        return None


def filter_illiquid_strikes(option_chain, min_volume=100):
    """Flag strikes with low contract volume (< min_volume) to prevent slippage traps."""
    for item in option_chain:
        ce_vol = item.get("ce_volume") or 0
        pe_vol = item.get("pe_volume") or 0
        item["ce_liquid"] = ce_vol >= min_volume
        item["pe_liquid"] = pe_vol >= min_volume
    return option_chain


def get_account_balance(smart_api):
    """Fetch available cash balance from Angel One RMS limit endpoint."""
    try:
        data = smart_api.rmsLimit()
        available = data.get("data", {}).get("availablecash")
        return float(available) if available is not None else None
    except Exception as exc:
        logger.warning("Error fetching account balance: %s", exc)
        return None


def get_gap_type(spot_data):
    """Classify session opening gap relative to previous close."""
    if not spot_data:
        return "No gap data"
    change = spot_data.get("change_pct", 0)
    if change >= 0.5:
        return f"Gap up {change}%"
    if change <= -0.5:
        return f"Gap down {change}%"
    return "Flat open"


def get_full_market_snapshot(previous_oi_state=None):
    """Fetch complete live Nifty F&O market snapshot in one cycle."""
    smart_api = get_angel_session()
    if not smart_api:
        return None

    spot_data = get_nifty_spot(smart_api)
    prev_ohlc = get_prev_day_ohlc(smart_api)
    balance   = get_account_balance(smart_api)

    if not spot_data:
        return None

    spot       = spot_data["spot"]
    atm_strike = get_atm_strike(spot)
    expiries   = get_weekly_expiries(config.NUM_EXPIRIES)

    full_chain = []
    for expiry in expiries:
        chain = get_option_chain_for_expiry(smart_api, expiry, spot, atm_strike)
        full_chain.extend(chain)

    oi_change, new_oi_state = get_oi_change_rate(full_chain, previous_oi_state)

    full_chain = filter_illiquid_strikes(full_chain)
    pcr        = calculate_pcr(full_chain)
    max_pain   = calculate_max_pain(full_chain)

    return {
        "spot_data":         spot_data,
        "prev_ohlc":         prev_ohlc,
        "atm_strike":        atm_strike,
        "option_chain":      full_chain,
        "oi_change_rate":    oi_change,
        "new_oi_state":      new_oi_state,
        "pcr":               pcr,
        "max_pain":          max_pain,
        "account_balance":   balance,
        "expiries":          expiries,
        "is_expiry_day":     is_expiry_day(),
        "gap_type":          get_gap_type(spot_data),
        "smart_api_session": smart_api,
        "timestamp":         config.now_ist().strftime("%Y-%m-%d %H:%M:%S"),
    }


if __name__ == "__main__":
    snap = get_full_market_snapshot()
    if snap:
        print(f"Spot: {snap['spot_data']}")
        print(f"ATM: {snap['atm_strike']} | PCR: {snap['pcr']} | Max Pain: {snap['max_pain']}")
        print(f"Expiry Day: {snap['is_expiry_day']} | Chain Entries: {len(snap['option_chain'])}")
    else:
        print("Failed — verify Angel One credentials in .env")
