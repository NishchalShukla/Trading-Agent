"""
greeks_calculator.py
Computes Black-Scholes options Greeks (Delta, Theta, Gamma, Vega) for each strike
using Angel One Implied Volatility (IV) and `mibian`, with deterministic moneyness
delta fallback when IV or `mibian` is unavailable.
"""

import logging
from datetime import datetime

import config

logger = logging.getLogger(__name__)

try:
    import mibian
    MIBIAN_AVAILABLE = True
except ImportError:
    MIBIAN_AVAILABLE = False
    logger.warning("mibian not installed; falling back to simplified Greek estimates.")


RISK_FREE_RATE = 6.5  # Approximate RBI repo rate (%)


def days_to_expiry(expiry_str, reference_date=None):
    """
    Calculate calendar days from IST today to expiry.
    Supports DDMMMYY, DDMMMYYYY, and DD-MMM-YYYY formats.
    """
    if not expiry_str:
        return 7

    today = reference_date or config.now_ist().date()
    date_formats = ["%d%b%y", "%d%b%Y", "%d-%b-%Y"]
    for fmt in date_formats:
        try:
            expiry_date = datetime.strptime(expiry_str.upper(), fmt).date()
            delta = (expiry_date - today).days
            return max(delta, 0)
        except ValueError:
            continue

    return 7


def bs_greeks(spot, strike, days, iv_pct, option_type="CE"):
    """
    Calculate Black-Scholes Greeks via mibian.
    Uses 0.5 day on expiry day (days == 0) so intraday 0DTE Greeks remain valid.
    """
    if not MIBIAN_AVAILABLE or days < 0 or not iv_pct or iv_pct <= 0:
        return None

    effective_days = days if days > 0 else 0.5
    try:
        bs = mibian.BS(
            [spot, strike, RISK_FREE_RATE, effective_days],
            volatility=iv_pct,
        )
        if option_type.upper() == "CE":
            return {
                "delta": round(bs.callDelta, 4),
                "theta": round(bs.callTheta, 2),
                "gamma": round(bs.gamma, 6),
                "vega":  round(bs.vega, 4),
            }
        return {
            "delta": round(bs.putDelta, 4),
            "theta": round(bs.putTheta, 2),
            "gamma": round(bs.gamma, 6),
            "vega":  round(bs.vega, 4),
        }
    except Exception as exc:
        logger.debug("mibian error: %s", exc)
        return None


def simplified_delta(spot, strike, option_type="CE"):
    """
    Directional delta approximation when IV or mibian is unavailable:
      - CE delta in [0.01, 0.99]  (ATM ~ +0.50)
      - PE delta in [-0.99, -0.01] (ATM ~ -0.50)
    """
    if not spot or spot <= 0:
        return 0.5 if option_type.upper() == "CE" else -0.5

    moneyness = (spot - strike) / spot
    if option_type.upper() == "CE":
        raw = 0.5 + moneyness * 5
        return round(max(0.01, min(0.99, raw)), 2)

    raw = -0.5 + moneyness * 5
    return round(max(-0.99, min(-0.01, raw)), 2)


def enrich_chain_with_greeks(option_chain, spot):
    """Enrich option chain entries in-place with CE/PE Delta, Theta, Gamma, and DTE."""
    for item in option_chain:
        strike = item["strike"]
        expiry = item["expiry"]
        dte    = days_to_expiry(expiry)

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
    """Format ATM ± 2 strikes with Greeks into a concise prompt block."""
    atm = round(spot / 50) * 50
    relevant = [
        s for s in option_chain
        if abs(s["strike"] - atm) <= 100
    ]

    lines = []
    for s in relevant:
        tag = " (ATM)" if s.get("is_atm") else ""
        lines.append(
            f"  {s['expiry']} {s['strike']}CE{tag}: "
            f"Price={s.get('ce_price')}, Delta={s.get('ce_delta')}, "
            f"Theta={s.get('ce_theta')}, IV={s.get('ce_iv')}, "
            f"OI={s.get('ce_oi')}, Liquid={s.get('ce_liquid')}"
        )
        lines.append(
            f"  {s['expiry']} {s['strike']}PE{tag}: "
            f"Price={s.get('pe_price')}, Delta={s.get('pe_delta')}, "
            f"Theta={s.get('pe_theta')}, IV={s.get('pe_iv')}, "
            f"OI={s.get('pe_oi')}, Liquid={s.get('pe_liquid')}"
        )

    return "\n".join(lines) if lines else "Greeks data unavailable"


if __name__ == "__main__":
    if MIBIAN_AVAILABLE:
        print("Test ATM CE Greeks:", bs_greeks(24000, 24000, 7, 14.5, "CE"))
        print("Test ATM PE Greeks:", bs_greeks(24000, 24000, 7, 14.5, "PE"))
    else:
        print("Simplified Delta ATM CE/PE:", simplified_delta(24000, 24000, "CE"), simplified_delta(24000, 24000, "PE"))
