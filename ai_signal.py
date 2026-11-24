"""
ai_signal.py
AI Decision Orchestrator for Nifty F&O Signal Workstation.

Supports two operating modes:
  1. Position Management Mode (when holding an open trade):
       Routes directly to `position_agent` -> HOLD / WAIT / TRAIL / PARTIAL_EXIT / EXIT.
  2. Scanning Mode (when flat / looking for an asymmetric setup):
       - Multi-Agent Desk Mode (`multi_agent=True`): Runs `technical_agent` and
         `fundamental_agent` concurrently via `ThreadPoolExecutor` (staggered by
         1.0s to prevent provider burst throttling), then feeds both structured
         reports into `trade_agent` for final synthesis.
       - Streamlined Mode (`multi_agent=False`): Single-pass `trade_agent` call.
"""

from concurrent.futures import ThreadPoolExecutor
import logging
import time

import config
from agents.fundamental_agent import run_fundamental_agent
from agents.position_agent import run_position_agent
from agents.technical_agent import run_technical_agent
from agents.trade_agent import run_trade_agent

logger = logging.getLogger(__name__)


def _get_current_option_price(position, market_data):
    """Look up live option LTP from the active chain by strike + expiry + side."""
    chain  = market_data.get("option_chain", []) if market_data else []
    strike = position.get("strike")
    expiry = position.get("expiry")
    action = position.get("action", "")

    opt_type = "ce" if "CE" in action.upper() else "pe"

    for item in chain:
        if item["strike"] == strike and item["expiry"] == expiry:
            price = item.get(f"{opt_type}_price")
            if price is not None:
                return price
    return None


def _run_specialist_desk(market_data, technical_data, global_data, news_text, fii_dii_data):
    """Run Technical and Fundamental specialist agents concurrently."""
    def _delayed_fundamental():
        time.sleep(1.0)  # Gentle stagger to avoid concurrent API burst rate limits
        return run_fundamental_agent(global_data, news_text, fii_dii_data)

    with ThreadPoolExecutor(max_workers=2) as pool:
        tech_future = pool.submit(run_technical_agent, technical_data, market_data or {})
        fund_future = pool.submit(_delayed_fundamental)
        tech_report = tech_future.result()
        fund_report = fund_future.result()

    return tech_report, fund_report


def get_decision(market_data, technical_data, global_data,
                 news_text, fii_dii_data, budget, position=None, multi_agent=None):
    """
    Single entry point for all AI trading decisions.

    Returns:
        dict — either a scanning decision (`_mode="scanning"`, `decision="TRADE|WAIT|NO_TRADE"`)
               or a position directive (`_mode="position"`, `directive="HOLD|WAIT|TRAIL|PARTIAL_EXIT|EXIT"`).
    """
    use_multi_agent = config.MULTI_AGENT_MODE if multi_agent is None else bool(multi_agent)

    try:
        if position and position.get("action"):
            current_price = _get_current_option_price(position, market_data)
            result = run_position_agent(
                position, market_data or {}, technical_data, current_price
            )
            result["_mode"] = "position"
            return result

        tech_report, fund_report = None, None
        if use_multi_agent:
            tech_report, fund_report = _run_specialist_desk(
                market_data, technical_data, global_data, news_text, fii_dii_data
            )

        result = run_trade_agent(
            market_data, technical_data, global_data,
            news_text, fii_dii_data, budget,
            tech_report=tech_report, fund_report=fund_report,
        )
        result["_mode"] = "scanning"
        if tech_report:
            result["_tech_report"] = tech_report
        if fund_report:
            result["_fund_report"] = fund_report
        return result

    except Exception as exc:
        logger.exception("Orchestrator error: %s", exc)
        return {
            "_mode":      "scanning",
            "decision":   "NO_TRADE",
            "reasoning":  f"Orchestrator error: {exc}",
            "confidence": "Low",
        }
