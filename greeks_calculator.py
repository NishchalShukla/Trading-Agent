"""
greeks_calculator.py
Extracts or calculates options Greeks for each strike in the option chain.
Delta, Theta, Gamma, Implied Volatility (IV).

Priority order:
1. Use IV from Angel One directly if returned in option chain data
2. If not available, calculate using Black-Scholes via mibian library
"""

import math
from datetime import datetime
import config

try:
    import mibian
    MIBIAN_AVAILABLE = True
except ImportError:
    MIBIAN_AVAILABLE = False
    print("mibian not installed. Run: pip install mibian")
    print("Falling back to simplified Greek estimates.")


RISK_FREE_RATE = 6.5    # RBI repo rate approximate — update periodically


def days_to_expiry(expiry_str):
    """
    Calculate calendar days from now to expiry with multi-format fallback parsing.
    Supports DDMMMYY, DDMMMYYYY, and DD-MMM-YYYY.
    """
    if not expiry_str:
        return 7

    date_formats = ["%d%b%y", "%d%b%Y", "%d-%b-%Y"]
    for fmt in date_formats:
        try:
            expiry_date = datetime.strptime(expiry_str, fmt)
            delta = (expiry_date - datetime.now()).days
            return max(delta, 0)
        except ValueError:
            continue

    return 7  # Safe default fallback # fallback — assume 1 week # fallback — assume 1 week  # fallback — assume 1 week


def bs_greeks(spot, strike, days, iv_pct, option_type="CE"):
    """
    Calculate Greeks using Black-Scholes via mibian.
    iv_pct: implied volatility in percentage (e.g. 14.5 for 14.5%)
    option_type: "CE" or "PE"
    Returns dict of delta, theta, gamma or None if mibian unavailable.
    """
    if not MIBIAN_AVAILABLE or days <= 0:
        return None
    try:
        bs = mibian.BS(
            [spot, strike, RISK_FREE_RATE, days],
            volatility=iv_pct
        )
        if option_type == "CE":
            return {
                "delta": round(bs.callDelta, 4),
                "theta": round(bs.callTheta, 2),
                "gamma": round(bs.gamma, 6),
                "vega":  round(bs.vega, 4)
            }
        else:
            return {
                "delta": round(bs.putDelta, 4),
                "theta": round(bs.putTheta, 2),
                "gamma": round(bs.gamma, 6),
                "vega":  round(bs.vega, 4)
            }
    except Exception as e:
        print(f"mibian error: {e}")
        return None


def simplified_delta(spot, strike, option_type="CE"):
    """
    Simplified delta estimate when mibian is unavailable.
    ATM delta ~0.5, ITM delta closer to 1, OTM closer to 0.
    Not precise but useful as directional indicator.
    """
    moneyness = (spot - strike) / spot
    if option_type == "CE":
        raw = 0.5 + moneyness * 5
    else:
        raw = -0.5 + moneyness * 5
    return round(max(0.0, min(1.0, raw)), 2)


def enrich_chain_with_greeks(option_chain, spot):
    """
    Main function — takes raw option chain from market_data.py
    and adds Greeks to each strike entry.
    Mutates in place and also returns the enriched chain.
    """
    for item in option_chain:
        strike  = item["strike"]
        expiry  = item["expiry"]
        dte     = days_to_expiry(expiry)

        # CE Greeks
        ce_iv = item.get("ce_iv")
        if ce_iv and MIBIAN_AVAILABLE:
            greeks = bs_greeks(spot, strike, dte, ce_iv, "CE")
            item["ce_delta"] = greeks["delta"] if greeks else simplified_delta(spot, strike, "CE")
            item["ce_theta"] = greeks["theta"] if greeks else None
            item["ce_gamma"] = greeks["gamma"] if greeks else None
        else:
            item["ce_delta"] = simplified_delta(spot, strike, "CE")
            item["ce_theta"] = None
            item["ce_gamma"] = None

        # PE Greeks
        pe_iv = item.get("pe_iv")
        if pe_iv and MIBIAN_AVAILABLE:
            greeks = bs_greeks(spot, strike, dte, pe_iv, "PE")
            item["pe_delta"] = greeks["delta"] if greeks else simplified_delta(spot, strike, "PE")
            item["pe_theta"] = greeks["theta"] if greeks else None
            item["pe_gamma"] = greeks["gamma"] if greeks else None
        else:
            item["pe_delta"] = simplified_delta(spot, strike, "PE")
            item["pe_theta"] = None
            item["pe_gamma"] = None

        item["dte"] = dte

    return option_chain


def format_greeks_for_prompt(option_chain, spot):
    """
    Format top strikes with their Greeks into a clean string for AI prompts.
    Only shows ATM ±2 strikes to keep prompt concise.
    """
    atm = round(spot / 50) * 50
    relevant = [
        s for s in option_chain
        if abs(s["strike"] - atm) <= 100
    ]

    lines = []
    for s in relevant:
        tag = " (ATM)" if s["is_atm"] else ""
        ce_line = (
            f"  {s['expiry']} {s['strike']}CE{tag}: "
            f"Price={s.get('ce_price')}, Delta={s.get('ce_delta')}, "
            f"Theta={s.get('ce_theta')}, IV={s.get('ce_iv')}, "
            f"OI={s.get('ce_oi')}, Liquid={s.get('ce_liquid')}"
        )
        pe_line = (
            f"  {s['expiry']} {s['strike']}PE{tag}: "
            f"Price={s.get('pe_price')}, Delta={s.get('pe_delta')}, "
            f"Theta={s.get('pe_theta')}, IV={s.get('pe_iv')}, "
            f"OI={s.get('pe_oi')}, Liquid={s.get('pe_liquid')}"
        )
        lines.append(ce_line)
        lines.append(pe_line)

    return "\n".join(lines) if lines else "Greeks data unavailable"


if __name__ == "__main__":
    print("greeks_calculator.py ready")
    if MIBIAN_AVAILABLE:
        test = bs_greeks(24000, 24000, 7, 14.5, "CE")
        print("Test ATM CE Greeks:", test)
    else:
        print("Install mibian for full Greeks calculation: pip install mibian")
