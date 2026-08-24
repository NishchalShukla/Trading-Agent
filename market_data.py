"""
market_data.py
Fetches all live Nifty market data from Angel One SmartAPI only.
- Multiple expiries (current + next weekly)
- ITM, ATM, OTM strikes
- OI change rate (not just snapshot)
- PCR, max pain, liquidity filter
- Account balance auto-fetch

NOTE: No yfinance here. yfinance NSE data is delayed 15+ minutes.
All live Nifty data must come from Angel One.

IMPORTANT — RATE LIMITING:
Angel One blocks rapid repeated searchScrip calls ("exceeding access rate").
Instead of calling searchScrip once per strike (50+ calls per refresh), we
download Angel One's full instrument master file ONCE, cache it locally,
and look up tokens from that cached file instead. This avoids rate limits
entirely and is much faster.
"""

import time
import json
import os
import requests
from datetime import datetime, timedelta
import config
from angel_auth import get_angel_session

def sanitize_symbol(symbol):
    """Strips spaces, decimals, and forces uppercase for strict API matching."""
    return str(symbol).replace(" ", "").replace(".0", "").upper()



INSTRUMENT_MASTER_URL  = "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"
INSTRUMENT_CACHE_FILE  = "data/instrument_master.json"
INSTRUMENT_CACHE_HOURS = 20   

_instrument_cache = None  


def _download_instrument_master():
    """Downloads Angel One's full instrument list and caches it to disk."""
    print("Downloading Angel One instrument master (one-time, ~1-2 min)...")
    response = requests.get(INSTRUMENT_MASTER_URL, timeout=60)
    data = response.json()
    os.makedirs("data", exist_ok=True)
    with open(INSTRUMENT_CACHE_FILE, "w") as f:
        json.dump({"downloaded_at": datetime.now().isoformat(), "instruments": data}, f)
    print(f"Instrument master cached: {len(data)} instruments")
    return data


def get_instrument_master():
    """
    Returns the instrument list, using local cache if fresh (under 20 hours old).
    This replaces repeated searchScrip API calls that were hitting rate limits.
    """
    global _instrument_cache
    if _instrument_cache is not None:
        return _instrument_cache

    if os.path.exists(INSTRUMENT_CACHE_FILE):
        try:
            with open(INSTRUMENT_CACHE_FILE) as f:
                cached = json.load(f)
            downloaded_at = datetime.fromisoformat(cached["downloaded_at"])
            age_hours = (datetime.now() - downloaded_at).total_seconds() / 3600
            if age_hours < INSTRUMENT_CACHE_HOURS:
                _instrument_cache = cached["instruments"]
                return _instrument_cache
        except Exception:
            pass  # cache corrupted or unreadable, re-download below

    _instrument_cache = _download_instrument_master()
    return _instrument_cache


# def find_option_token(symbol, expiry, strike, option_type):
#     """
#     Looks up an option's token and trading symbol from the cached instrument
#     master instead of calling searchScrip (which is rate-limited).
#     expiry format expected: 'DDMMMYY' e.g. '02JUL26'
#     """
#     instruments = get_instrument_master()
#     target_symbol = f"{symbol}{expiry}{strike}{option_type}"

#     for inst in instruments:
#         if inst.get("symbol") == target_symbol and inst.get("exch_seg") == "NFO":
#             return {
#                 "token": inst.get("token"),
#                 "tradingsymbol": inst.get("symbol")
#             }
#     return None

def find_option_token(instrument_master, symbol_to_find):
    target_symbol = sanitize_symbol(symbol_to_find)
    
    for item in instrument_master:
        if sanitize_symbol(item.get("symbol", "")) == target_symbol:
            return {
                "token": item.get("token"),
                "symbol": item.get("symbol")   # exact original string from Angel One
            }
            
    return None


def get_atm_strike(spot, step=50):
    """Round spot to nearest strike step."""
    return round(spot / step) * step


def get_weekly_expiries(n=2):
    """
    Returns the next N weekly expiry dates in Angel One format (DDMMMYY uppercase).
    Nifty weekly expiry = every Tuesday (1 = Tuesday in Python's 0-indexed weekday).
    """
    expiries = []
    today = datetime.now()
    days_ahead = (1 - today.weekday()) % 7  # 1 = Tuesday
    if days_ahead == 0 and today.hour >= 15:
        days_ahead = 7
    for i in range(n):
        expiry_date = today + timedelta(days=days_ahead + i * 7)
        expiries.append(expiry_date.strftime("%d%b%y").upper())
    return expiries


def is_expiry_day():
    """True if today is Tuesday (weekly Nifty expiry)."""
    return datetime.now().weekday() == 1  # 1 = Tuesday


# ── Spot price ──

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
            "change_pct": change_pct
        }
    except Exception as e:
        print(f"Error fetching spot: {e}")
        return None


# ── Previous day OHLC ──

def get_prev_day_ohlc(smart_api, retry_count=0):
    """
    Fetch previous day's OHLC for Nifty with rate limit backoff safety.
    """
    try:
        from_date = (datetime.now() - timedelta(days=4)).strftime("%Y-%m-%d %H:%M")
        to_date   = datetime.now().strftime("%Y-%m-%d %H:%M")
        params = {
            "exchange": "NSE",
            "symboltoken": config.NIFTY_TOKEN,
            "interval": "ONE_DAY",
            "fromdate": from_date,
            "todate": to_date
        }
        
        # 1-second delay before historical call
        time.sleep(1.0)
        
        try:
            data = smart_api.getCandleData(params)
        except Exception as api_err:
            if retry_count < 2:
                time.sleep(2.0)
                return get_prev_day_ohlc(smart_api, retry_count + 1)
            print(f"Prev day OHLC rate limit error: {api_err}")
            return None

        if isinstance(data, dict) and data.get("status") is False:
            if retry_count < 2:
                time.sleep(2.0)
                return get_prev_day_ohlc(smart_api, retry_count + 1)
            print(f"Prev day OHLC error: {data.get('message')}")
            return None

        candles = data.get("data", []) if isinstance(data, dict) else []
        if len(candles) >= 2:
            prev = candles[-2]  # [timestamp, open, high, low, close, volume]
            return {
                "prev_open":  prev[1],
                "prev_high":  prev[2],
                "prev_low":   prev[3],
                "prev_close": prev[4]
            }
        elif len(candles) == 1:
            prev = candles[0]
            return {
                "prev_open":  prev[1],
                "prev_high":  prev[2],
                "prev_low":   prev[3],
                "prev_close": prev[4]
            }
        return None
    except Exception as e:
        print(f"Error fetching prev day OHLC: {e}")
        return None


# ── Option chain ──

def get_option_chain_for_expiry(smart_api, expiry, spot, atm_strike):
    """
    Fetch CE and PE data for ITM, ATM, and OTM strikes for one expiry.
    Returns list of strike dicts with price, OI, volume, IV if available.
    """
    strike_range = config.STRIKE_RANGE
    strikes = [
        atm_strike + (i * 50)
        for i in range(-strike_range, strike_range + 1)
    ]

    chain = []
    for strike in strikes:
        distance = strike - atm_strike
        if distance < 0:
            moneyness_ce = "ITM"
            moneyness_pe = "OTM"
        elif distance > 0:
            moneyness_ce = "OTM"
            moneyness_pe = "ITM"
        else:
            moneyness_ce = "ATM"
            moneyness_pe = "ATM"

        ce_data = _fetch_option_ltp(smart_api, "NIFTY", expiry, strike, "CE")
        pe_data = _fetch_option_ltp(smart_api, "NIFTY", expiry, strike, "PE")

        chain.append({
            "strike":        strike,
            "expiry":        expiry,
            "moneyness_ce":  moneyness_ce,
            "moneyness_pe":  moneyness_pe,
            "is_atm":        strike == atm_strike,
            "ce_price":      ce_data.get("ltp")    if ce_data else None,
            "ce_oi":         ce_data.get("oi")     if ce_data else None,
            "ce_volume":     ce_data.get("volume") if ce_data else None,
            "ce_iv":         ce_data.get("iv")     if ce_data else None,
            "pe_price":      pe_data.get("ltp")    if pe_data else None,
            "pe_oi":         pe_data.get("oi")     if pe_data else None,
            "pe_volume":     pe_data.get("volume") if pe_data else None,
            "pe_iv":         pe_data.get("iv")     if pe_data else None,
        })

    return chain


def _fetch_option_ltp(smart_api, symbol, expiry, strike, option_type):
    try:
        target_symbol = f"{symbol}{expiry}{strike}{option_type}"
        instrument_master = get_instrument_master()
        found = find_option_token(instrument_master, target_symbol)

        print(f"Looking for: {target_symbol} -> Found: {found}")   # ADD THIS LINE

        if not found:
            return {}

        token          = found["token"]
        trading_symbol = found["symbol"]

        # ltp_data = smart_api.ltpData("NFO", trading_symbol, token)
        # d = ltp_data.get("data", {})


        quote_data = smart_api.getMarketData(mode="FULL", exchangeTokens={"NFO": [token]})
        fetched = quote_data.get("data", {}).get("fetched", [])
        d = fetched[0] if fetched else {}

        time.sleep(0.05)  # low-latency delay for fast option snapshot fetching

        return {
            "ltp":    d.get("ltp"),
            "oi":     d.get("opnInterest"),
            "volume": d.get("tradeVolume") or d.get("volume"),
            "iv":     d.get("impliedVolatility")
        }
    except Exception as e:
        print(f"LTP FETCH FAILED for {target_symbol}: {e}") 
        return {}


# ── OI snapshot for change-rate calculation ──
_oi_snapshot_cache = {}

# ── OI snapshot for change-rate calculation ──

def get_oi_change_rate(current_chain, previous_oi_state):
    """
    Compares current OI against cached snapshot from previous runs.
    Returns which strikes are seeing active OI buildup right now.
    """
    if previous_oi_state is None:
        previous_oi_state = {}

    now = time.time()
    result = []
    new_oi_state = {}

    for item in current_chain:
        key = f"{item['expiry']}_{item['strike']}"
        prev = previous_oi_state.get(key, {})
        
        prev_ce_oi = prev.get("ce_oi") or item["ce_oi"] or 0
        prev_pe_oi = prev.get("pe_oi") or item["pe_oi"] or 0
        curr_ce_oi = item["ce_oi"] or 0
        curr_pe_oi = item["pe_oi"] or 0

        result.append({
            "strike":         item["strike"],
            "expiry":         item["expiry"],
            "ce_oi_change":   curr_ce_oi - prev_ce_oi,
            "pe_oi_change":   curr_pe_oi - prev_pe_oi,
        })

        new_oi_state[key] = {
            "ce_oi": item["ce_oi"],
            "pe_oi": item["pe_oi"],
            "ts":    now
        }

    return result, new_oi_state


def calculate_pcr(option_chain):
    """Calculate Put-Call Ratio from total OI across all strikes and expiries."""
    total_ce = sum((s.get("ce_oi") or 0) for s in option_chain)
    total_pe = sum((s.get("pe_oi") or 0) for s in option_chain)
    if total_ce == 0:
        return None
    return round(total_pe / total_ce, 2)


def calculate_max_pain(option_chain):
    """
    Max pain = strike where total option writer loss is minimised.
    Markets often gravitate here near expiry.
    Only uses current week expiry data for this calculation.
    """
    try:
        current_expiry = option_chain[0]["expiry"] if option_chain else None
        strikes = list(set(
            s["strike"] for s in option_chain
            if s["expiry"] == current_expiry
        ))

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
    except Exception as e:
        print(f"Max pain calculation error: {e}")
        return None


def filter_illiquid_strikes(option_chain, min_volume=100):
    """
    Flags strikes where CE or PE volume is very low — wide bid-ask spread risk.
    AI should avoid recommending these.
    """
    for item in option_chain:
        ce_vol = item.get("ce_volume") or 0
        pe_vol = item.get("pe_volume") or 0
        item["ce_liquid"] = ce_vol >= min_volume
        item["pe_liquid"] = pe_vol >= min_volume
    return option_chain


def get_account_balance(smart_api):
    """Fetch available trading balance from Angel One account."""
    try:
        data = smart_api.rmsLimit()
        available = data.get("data", {}).get("availablecash")
        return float(available) if available else None
    except Exception as e:
        print(f"Error fetching account balance: {e}")
        return None



def get_gap_type(spot_data):
    """Detect gap up or gap down at open vs yesterday's close."""
    if not spot_data:
        return "No gap data"
    change = spot_data.get("change_pct", 0)
    if change >= 0.5:
        return f"Gap up {change}%"
    elif change <= -0.5:
        return f"Gap down {change}%"
    return "Flat open"



def get_full_market_snapshot(previous_oi_state=None):
    """
    Master function — call this to get everything in one go.
    Returns all live Nifty data needed by all three agents.
    """
    smart_api = get_angel_session()
    if not smart_api:
        return None

    spot_data    = get_nifty_spot(smart_api)
    prev_ohlc    = get_prev_day_ohlc(smart_api)
    balance      = get_account_balance(smart_api)

    if not spot_data:
        return None

    spot         = spot_data["spot"]
    atm_strike   = get_atm_strike(spot)
    expiries     = get_weekly_expiries(config.NUM_EXPIRIES)

    full_chain = []
    for expiry in expiries:
        chain = get_option_chain_for_expiry(smart_api, expiry, spot, atm_strike)
        full_chain.extend(chain)

    oi_change, new_oi_state = get_oi_change_rate(full_chain, previous_oi_state)
    
    full_chain   = filter_illiquid_strikes(full_chain)
    pcr          = calculate_pcr(full_chain)
    max_pain     = calculate_max_pain(full_chain)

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
    "smart_api_session": smart_api,   # ADD THIS LINE — enables session reuse in app.py
    "timestamp":         datetime.now().strftime("%Y-%m-%d %H:%M:%S")
}


if __name__ == "__main__":
    snap = get_full_market_snapshot()
    if snap:
        print(f"Spot: {snap['spot_data']}")
        print(f"ATM: {snap['atm_strike']}")
        print(f"PCR: {snap['pcr']}")
        print(f"Max pain: {snap['max_pain']}")
        print(f"Expiry day: {snap['is_expiry_day']}")
        print(f"Balance: {snap['account_balance']}")
        print(f"Chain entries: {len(snap['option_chain'])}")
    else:
        print("Failed — check credentials in config.py")
