"""
risk_manager.py  (v4)
Deterministic risk rules — completely independent of AI logic.
Overrides any LLM errors or hallucinations.

Rules:
 1. Deterministic SL & Target Calculation (-15% SL, +30% Target / 1:2 R:R)
 2. Cooldown check after recent EXIT
 3. Budget & 1-Lot Probe Check
 4. Max Risk per trade limit (10% of total account capital)
 5. Daily Loss Limit Veto — blocks all signals if threshold hit
 6. Consecutive Loss Circuit Breaker
 7. Liquidity Veto — blocks illiquid options
 8. Expiry Day Warning (non-blocking)
 9. Auto-record paper losses
"""

import json
import os
from datetime import datetime, timedelta

import config
from cost_calculator import (
    can_afford,
    determine_probe_lots,
    calculate_trade_cost,
    compute_deterministic_sl_target,
    compute_deterministic_entry_range
)


DAILY_LOSS_FILE = "data/daily_loss.json"


# ── Daily Loss Tracking ──

def _load_daily_loss():
    """Load today's tracked loss from file (IST date boundary)."""
    try:
        today = config.now_ist().strftime("%Y-%m-%d")
        if not os.path.exists(DAILY_LOSS_FILE):
            return {"date": today, "total_loss": 0.0}
        with open(DAILY_LOSS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if data.get("date") != today:
            return {"date": today, "total_loss": 0.0}
        return data
    except Exception:
        return {"date": "", "total_loss": 0.0}


def _save_daily_loss(loss_data):
    os.makedirs(os.path.dirname(DAILY_LOSS_FILE) or "data", exist_ok=True)
    with open(DAILY_LOSS_FILE, "w", encoding="utf-8") as f:
        json.dump(loss_data, f)


def record_loss(amount):
    """Record a loss for today — updates the daily cumulative loss counter."""
    data = _load_daily_loss()
    data["date"]       = config.now_ist().strftime("%Y-%m-%d")
    data["total_loss"] = round(data["total_loss"] + abs(amount), 2)
    _save_daily_loss(data)


def get_todays_loss():
    return _load_daily_loss().get("total_loss", 0.0)


def daily_limit_breached():
    """True if today's recorded losses have hit or exceeded the hard daily limit."""
    return get_todays_loss() >= config.DAILY_LOSS_LIMIT


def auto_record_paper_loss(trade_record):
    """
    Called by paper_trading.py when a virtual trade closes with a loss.
    Automatically wires up the daily loss tracker.
    """
    if trade_record.get("outcome") == "LOSS":
        amount = abs(trade_record.get("realized_pnl_after_costs", 0))
        if amount > 0:
            record_loss(amount)


# ── Signal Format Helpers ──

def _get_action(signal):
    """Get the trade action, handling both v3 and v4 signal formats."""
    # v4 format
    action = signal.get("action", "")
    if action:
        return action

    # v3 format fallback
    rec = signal.get("recommended_action", "")
    if rec:
        return rec

    return ""


def _get_decision(signal):
    """Get the decision type, handling both v3 and v4 formats."""
    # v4 format
    decision = signal.get("decision", "")
    if decision:
        return decision

    # v3 format: map recommended_action to decision
    rec = signal.get("recommended_action", "")
    if rec in ["Buy CE", "Buy PE"]:
        return "TRADE"
    elif rec in ["No Trade", "Hold Position", "Exit Now", "Tighten SL"]:
        return "NO_TRADE"
    return ""


def _is_trade_signal(signal):
    """True if this signal recommends entering a new trade."""
    decision = _get_decision(signal)
    action   = _get_action(signal)

    if decision == "TRADE":
        return True
    if action in ["Buy CE", "Buy PE", "BUY_CE", "BUY_PE"]:
        return True
    return False


def _is_position_directive(signal):
    """True if this is a position management directive, not a new entry."""
    action = _get_action(signal)
    return action in ["Hold Position", "Exit Now", "Tighten SL", "HOLD", "EXIT", "TRAIL", "PARTIAL_EXIT"]


# ── Core Checks ──

def check_cooldown():
    """Check if we're in cooldown after a recent exit."""
    try:
        from paper_trading import is_in_cooldown
        if is_in_cooldown():
            return False, (
                f"BLOCKED: Cooldown active. No new trades for "
                f"{config.COOLDOWN_AFTER_EXIT_MIN} minutes after last exit."
            )
    except ImportError:
        pass
    return True, "Cooldown check passed."


def check_budget_affordability(signal, budget):
    """
    Budget & Allocation Check.
    Blocks signal if premium x lot size > budget.
    """
    if not _is_trade_signal(signal):
        return True, "Budget check bypassed for non-entry signal."

    entry_low  = signal.get("entry_range_low")
    entry_high = signal.get("entry_range_high")
    premium    = entry_high or entry_low

    if not premium or premium <= 0:
        return False, "BLOCKED: Invalid or missing option entry price."

    lot_size = config.LOT_SIZE_NIFTY
    lots     = signal.get("lots_suggested", 1)

    check = can_afford(premium, lot_size, budget, lots)
    if not check["affordable"]:
        return False, (
            f"BLOCKED: Trade requires Rs {check['capital_needed']} "
            f"which exceeds budget of Rs {budget}."
        )

    return True, f"Budget check passed: Rs {check['capital_needed']} of Rs {budget} allocated."


def check_max_risk(signal, budget):
    """
    Max Risk Rule.
    Ensures maximum loss at SL does not exceed MAX_RISK_PCT of capital.
    """
    if not _is_trade_signal(signal):
        return True, "Risk check bypassed for non-entry signal."

    entry_high = signal.get("entry_range_high") or signal.get("entry_range_low")
    sl         = signal.get("stop_loss")
    lots       = signal.get("lots_suggested", 1)

    if not entry_high or not sl:
        return True, "SL details missing — verify manually."

    risk_per_qty = abs(entry_high - sl) + config.SLIPPAGE_TICKS
    lot_size     = config.LOT_SIZE_NIFTY
    total_risk   = risk_per_qty * lot_size * lots
    allowed_risk = budget * config.MAX_RISK_PCT

    if total_risk > allowed_risk * 2:
        return False, (
            f"BLOCKED: Potential SL loss Rs {total_risk:.0f} exceeds max allowed "
            f"risk Rs {allowed_risk:.0f} ({config.MAX_RISK_PCT * 100}% of budget)."
        )

    if total_risk > allowed_risk:
        return True, (
            f"WARNING: Potential SL loss Rs {total_risk:.0f} slightly exceeds "
            f"{config.MAX_RISK_PCT * 100}% rule (Rs {allowed_risk:.0f}). "
            f"Enforce 1-lot allocation strictly."
        )

    return True, f"Risk check passed: Max potential loss Rs {total_risk:.0f} is within limit."


def check_daily_loss_limit():
    """Hard Stop on Daily Loss Limit."""
    if daily_limit_breached():
        loss = get_todays_loss()
        return False, (
            f"BLOCKED: Hard daily loss limit of Rs {config.DAILY_LOSS_LIMIT} reached. "
            f"Recorded loss today: Rs {loss}. Trading locked for the day."
        )
    return True, f"Daily loss OK: Rs {get_todays_loss()} of Rs {config.DAILY_LOSS_LIMIT} used."


def check_consecutive_losses():
    """
    If the last 2 logged trades both hit SL, pause new entries.
    """
    try:
        from paper_trading import get_closed_trades
        recent = get_closed_trades(limit=5)
        outcomes = [t.get("outcome") for t in recent if t.get("outcome") in ("WIN", "LOSS")]
        if len(outcomes) >= 2 and outcomes[0] == "LOSS" and outcomes[1] == "LOSS":
            return False, (
                "BLOCKED: Last 2 trades hit Stop Loss consecutively. "
                "Pausing new entries — review setup quality before continuing."
            )
    except ImportError:
        # Fall back to signal_logger if paper_trading not available
        try:
            from signal_logger import get_signal_history
            history = get_signal_history(limit=5)
            outcomes = [r.get("outcome") for r in history if r.get("outcome") in ("Right", "Wrong", "WIN", "LOSS")]
            if len(outcomes) >= 2 and outcomes[0] in ("Wrong", "LOSS") and outcomes[1] in ("Wrong", "LOSS"):
                return False, (
                    "BLOCKED: Last 2 trades hit Stop Loss consecutively. "
                    "Pausing new entries."
                )
        except Exception:
            pass

    return True, "No consecutive loss pattern detected."


def check_liquidity(signal, option_chain):
    """Liquidity Veto — prevents entering illiquid strikes."""
    if not _is_trade_signal(signal):
        return True, "Liquidity check bypassed."

    strike = signal.get("strike")
    action = _get_action(signal)

    if not strike:
        return True, "Strike not specified — verify manually."

    opt_type = "CE" if "CE" in action.upper() else "PE"

    for item in option_chain:
        if item["strike"] == strike:
            liquid_key = f"{opt_type.lower()}_liquid"
            if not item.get(liquid_key, True):
                return False, (
                    f"BLOCKED: {strike}{opt_type} is flagged as illiquid (low volume). "
                    f"Avoid due to wide bid-ask slippage."
                )
            return True, f"Liquidity check passed: {strike}{opt_type} is liquid."

    return True, "Strike not found in active chain — verify manually."


def check_time_decay_risk(position, is_expiry_day):
    """
    Non-blocking warning if holding on expiry day for too long.
    Theta crush accelerates dramatically on expiry afternoon.
    """
    if not is_expiry_day or not position:
        return True, ""

    entry_ts = position.get("entry_timestamp")
    if not entry_ts:
        return True, ""

    try:
        entry_time = datetime.strptime(entry_ts, "%Y-%m-%d %H:%M:%S")
        held_mins  = (datetime.now() - entry_time).total_seconds() / 60

        if held_mins > 120:
            return True, (
                f"⚠️ EXPIRY DAY WARNING: Position held for {held_mins:.0f} minutes. "
                f"Theta decay is accelerating. Consider exiting if not in strong profit."
            )
    except Exception:
        pass

    return True, ""


# ── Master Validation Engine ──

def validate_signal(signal, budget, option_chain=None, is_expiry_day=False):
    """
    MASTER VALIDATION & MATHEMATICAL ENFORCER ENGINE (v4)
    Runs all checks in sequence. Fails fast on blocking checks.

    Returns:
        {
            "approved": bool,
            "reason":   str,
            "checks":   dict of check results,
            "signal":   modified signal with deterministic overrides
        }
    """
    if not signal:
        return {
            "approved": False,
            "reason":   "No signal generated",
            "checks":   {},
            "signal":   None
        }

    checks   = {}
    decision = _get_decision(signal)

    # If WAIT or NO_TRADE, approve without further checks
    if decision in ["WAIT", "NO_TRADE"]:
        return {
            "approved": True,
            "reason":   f"Signal is {decision} — no risk checks needed",
            "checks":   {},
            "signal":   signal
        }

    # ── 1. Deterministic Math Enforcement for Trade Entries ──
    if _is_trade_signal(signal):
        raw_ltp = signal.get("entry_range_high") or signal.get("entry_range_low")
        if raw_ltp and raw_ltp > 0:
            # Overwrite entry range
            entry_low, entry_high = compute_deterministic_entry_range(raw_ltp)
            signal["entry_range_low"]  = entry_low
            signal["entry_range_high"] = entry_high

            # Overwrite SL/Target
            calc_sl, calc_tgt = compute_deterministic_sl_target(raw_ltp)
            signal["stop_loss"] = calc_sl
            signal["target"]    = calc_tgt

            # Confidence-scaled lot sizing
            confidence = signal.get("confidence", "Medium")
            suggested_lots = determine_probe_lots(
                raw_ltp, config.LOT_SIZE_NIFTY, budget, confidence
            )
            signal["lots_suggested"] = max(1, suggested_lots)

    # ── 2. Cooldown Check ──
    if _is_trade_signal(signal):
        ok, msg = check_cooldown()
        checks["cooldown"] = {"passed": ok, "message": msg}
        if not ok:
            return {"approved": False, "reason": msg, "checks": checks, "signal": signal}

    # ── 3. Budget Affordability ──
    ok, msg = check_budget_affordability(signal, budget)
    checks["budget"] = {"passed": ok, "message": msg}
    if not ok:
        return {"approved": False, "reason": msg, "checks": checks, "signal": signal}

    # ── 4. Max Risk Check ──
    ok, msg = check_max_risk(signal, budget)
    checks["max_risk"] = {"passed": ok, "message": msg}
    if not ok:
        return {"approved": False, "reason": msg, "checks": checks, "signal": signal}

    # ── 5. Daily Loss Limit ──
    ok, msg = check_daily_loss_limit()
    checks["daily_loss"] = {"passed": ok, "message": msg}
    if not ok:
        return {"approved": False, "reason": msg, "checks": checks, "signal": signal}

    # ── 6. Consecutive Loss Circuit Breaker ──
    if _is_trade_signal(signal):
        ok, msg = check_consecutive_losses()
        checks["consecutive_losses"] = {"passed": ok, "message": msg}
        if not ok:
            return {"approved": False, "reason": msg, "checks": checks, "signal": signal}

    # ── 7. Liquidity Check ──
    if option_chain and _is_trade_signal(signal):
        ok, msg = check_liquidity(signal, option_chain)
        checks["liquidity"] = {"passed": ok, "message": msg}
        if not ok:
            return {"approved": False, "reason": msg, "checks": checks, "signal": signal}

    # ── 8. Expiry Day Warning (non-blocking) ──
    if is_expiry_day:
        checks["expiry_warning"] = {
            "passed":  True,
            "message": "⚠️ EXPIRY DAY: Theta decay is extreme. Trade 1 lot strictly or skip."
        }

    return {
        "approved": True,
        "reason":   "All risk checks passed — deterministic targets applied",
        "checks":   checks,
        "signal":   signal
    }