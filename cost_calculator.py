"""
cost_calculator.py
Calculates real net profit/loss after all trading costs:
  - Brokerage (flat per order)
  - STT (Securities Transaction Tax) on sell side
  - Exchange charges
  - GST on brokerage + exchange charges
  - Slippage on entry and exit

Also performs deterministic risk-reward calculation and capital allocation checks.
"""

import config


def calculate_trade_cost(premium, lot_size, num_lots=1):
    """
    Calculate total one-way and two-way costs for buying an option.
    Returns breakdown of all charges.
    """
    turnover  = premium * lot_size * num_lots

    brokerage = config.BROKERAGE_PER_ORDER  # flat per order (entry + exit)
    stt_buy   = 0                            # STT not charged on option buy side
    stt_sell  = (config.STT_PCT_SELL / 100) * turnover
    exchange  = (config.EXCHANGE_CHARGES / 100) * turnover
    gst       = config.GST_PCT * (brokerage + exchange)
    slippage  = config.SLIPPAGE_TICKS * lot_size * num_lots * 2  # entry + exit slippage

    total_cost = (brokerage * 2) + stt_sell + exchange + gst + slippage

    return {
        "premium":          premium,
        "lot_size":         lot_size,
        "num_lots":         num_lots,
        "turnover":         round(turnover, 2),
        "brokerage":        round(brokerage * 2, 2),
        "stt":              round(stt_sell, 2),
        "exchange_charges": round(exchange, 2),
        "gst":              round(gst, 2),
        "slippage":         round(slippage, 2),
        "total_cost":       round(total_cost, 2)
    }


def compute_deterministic_sl_target(entry_premium, risk_reward_ratio=2.0, sl_pct=0.15):
    """
    DETERMINISTIC MATHEMATICAL ENFORCER:
    Computes exact Stop Loss and Target prices based on Option Premium.
    Default: -15% SL, +30% Target (Strict 1:2 Risk-to-Reward Ratio).
    Prevents LLM math hallucinations.
    """
    if not entry_premium or entry_premium <= 0:
        return None, None

    stop_loss = round(entry_premium * (1.0 - sl_pct), 2)
    target    = round(entry_premium * (1.0 + (sl_pct * risk_reward_ratio)), 2)

    return stop_loss, target

def compute_deterministic_entry_range(ltp):
    """
    Deterministic entry range around current LTP — prevents AI from
    returning a zero-width or arbitrary range. Uses config.ENTRY_SLIPPAGE_BUFFER.
    """
    if not ltp or ltp <= 0:
        return None, None
    entry_low  = round(ltp - config.ENTRY_SLIPPAGE_BUFFER, 2)
    entry_high = round(ltp + config.ENTRY_SLIPPAGE_BUFFER, 2)
    return entry_low, entry_high


def can_afford(premium, lot_size, budget, num_lots=1):
    """
    Check if a trade is within budget.
    Total capital required = premium x lot_size x num_lots + entry costs.
    """
    cost       = calculate_trade_cost(premium, lot_size, num_lots)
    total_req  = cost["turnover"] + cost["total_cost"]
    return {
        "affordable":     total_req <= budget,
        "capital_needed": round(total_req, 2),
        "budget":         budget,
        "shortfall":      round(max(0, total_req - budget), 2)
    }


def determine_probe_lots(premium, lot_size, budget, confidence="Medium"):
    """
    CONFIDENCE-SCALED POSITION SIZING (configured via config.CONFIDENCE_ALLOCATION):
      - Low confidence:    up to 15% of budget
      - Medium confidence: up to 30% of budget
      - High confidence:   up to 50% of budget
    Always minimum 1 lot if affordable at all. Capped at 10 lots as a hard safety limit.
    """
    check_1 = can_afford(premium, lot_size, budget, 1)
    if not check_1["affordable"]:
        return 0  # Can't even afford 1 lot

    allocation_pct = config.CONFIDENCE_ALLOCATION.get(confidence, 0.20)
    max_capital_for_trade = budget * allocation_pct

    lots = 1
    while True:
        next_check = can_afford(premium, lot_size, budget, lots + 1)
        if not next_check["affordable"]:
            break
        if next_check["capital_needed"] > max_capital_for_trade:
            break
        lots += 1
        if lots >= 10:
            break

    return max(1, lots)


def format_cost_summary(premium, lot_size, budget, target_premium=None, sl_premium=None):
    """
    Returns a complete cost summary string for display in dashboard.
    """
    lots   = determine_probe_lots(premium, lot_size, budget)
    if lots == 0:
        return "Trade exceeds budget limits."

    cost   = calculate_trade_cost(premium, lot_size, lots)
    afford = can_afford(premium, lot_size, budget, lots)

    summary = (
        f"Capital Needed: Rs {afford['capital_needed']} "
        f"({'Within Budget' if afford['affordable'] else 'EXCEEDS BUDGET'})\n"
        f"Suggested Probe Allocation: {lots} Lot(s) ({lots * lot_size} qty)\n"
        f"Estimated Total Charges & Slippage: Rs {cost['total_cost']}"
    )
    return summary


if __name__ == "__main__":
    print("Cost Calculator Diagnostic — 24000 CE at Rs 95, Budget Rs 15,000")
    sl, tgt = compute_deterministic_sl_target(95.0)
    print(f"Deterministic SL: Rs {sl} | Target: Rs {tgt}")
    lots = determine_probe_lots(95.0, config.LOT_SIZE_NIFTY, 15000, confidence="High")
    print(f"Allocated Probe Lots: {lots}")