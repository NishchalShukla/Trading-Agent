"""
ai_signal.py  (v4)
Simplified orchestrator — routes to trade_agent or position_agent.
No more asyncio or ThreadPoolExecutor. One agent, one LLM call, one decision.
"""

import config
from agents.trade_agent    import run_trade_agent
from agents.position_agent import run_position_agent


def _get_current_option_price(position, market_data):
    """
    Look up the live premium for the held option from the option chain.
    Matches by strike + expiry + option type.
    """
    chain  = market_data.get("option_chain", []) if market_data else []
    strike = position.get("strike")
    expiry = position.get("expiry")
    action = position.get("action", "")

    opt_type = "ce" if "CE" in action.upper() else "pe"

    for item in chain:
        if item["strike"] == strike and item["expiry"] == expiry:
            price = item.get(f"{opt_type}_price")
            if price:
                return price
    return None


def get_decision(market_data, technical_data, global_data,
                 news_text, fii_dii_data, budget, position=None):
    """
    Single entry point for all AI decisions.

    Args:
        market_data:    Full market snapshot from market_data.py
        technical_data: RSI, EMA, patterns from candle_analysis.py
        global_data:    US markets, VIX from global_data.py
        news_text:      Formatted headlines from news_fetcher.py
        fii_dii_data:   FII/DII flows from fii_dii_data.py
        budget:         Available capital in Rs
        position:       Open position dict (from paper_trading) or None

    Returns:
        dict — either a trade decision (TRADE/WAIT/NO_TRADE)
               or a position directive (HOLD/WAIT/TRAIL/PARTIAL_EXIT/EXIT)
    """
    try:
        if position and position.get("action"):
            # ── POSITION MANAGEMENT MODE ──
            current_price = _get_current_option_price(position, market_data)
            result = run_position_agent(
                position, market_data, technical_data, current_price
            )
            result["_mode"] = "position"
            return result
        else:
            # ── SCANNING MODE ──
            result = run_trade_agent(
                market_data, technical_data, global_data,
                news_text, fii_dii_data, budget
            )
            result["_mode"] = "scanning"
            return result

    except Exception as e:
        import traceback; traceback.print_exc()
        return {
            "_mode":     "scanning",
            "decision":  "NO_TRADE",
            "reasoning": f"Orchestrator error: {e}",
            "confidence": "Low"
        }