"""
agents/trade_agent.py
Senior Trade Synthesis Agent — evaluates technical indicators, macro cues,
optional specialist analyst desk reports, and a pre-filtered shortlist of
liquid, affordable Greek-enriched option contracts to emit a single clear
decision: TRADE, WAIT, or NO_TRADE.
"""

import json
from together import Together
import config
from cost_calculator import determine_probe_lots, can_afford
from greeks_calculator import enrich_chain_with_greeks

SYSTEM_PROMPT = """You are an expert Nifty 50 F&O senior research analyst. Analyze ALL provided data and give ONE clear decision.

RULES:
1. TRADE — Only when >=3 confluences align (e.g., RSI/EMA alignment + volume-confirmed candle pattern + support/resistance trigger + supportive OI/macro).
2. WAIT — Setup is forming but not confirmed. Specify exact trigger conditions to watch.
3. NO_TRADE — Signals conflict, volume is weak, VIX is spiking unpredictably, or no asymmetric edge exists.
4. NEVER output null strikes when affordable options exist. Even for WAIT, specify the best watchlist strike.
5. entry_range_low/high must be OPTION PREMIUM prices (e.g., 85.50), NEVER Nifty spot prices.
6. Default lots_suggested to 1.

Respond strictly in JSON format."""


def build_affordable_chain_summary(option_chain, budget, spot, bias="Neutral"):
    """Pre-filter the option chain to liquid, budget-affordable strikes with Greeks."""
    lot_size = config.LOT_SIZE_NIFTY
    chain = enrich_chain_with_greeks(option_chain, spot) if option_chain and isinstance(spot, (int, float)) else (option_chain or [])

    if "Bullish" in str(bias):
        opt_types = ["CE"]
    elif "Bearish" in str(bias):
        opt_types = ["PE"]
    else:
        opt_types = ["CE", "PE"]

    affordable = []
    for opt_type in opt_types:
        price_key  = f"{opt_type.lower()}_price"
        liquid_key = f"{opt_type.lower()}_liquid"

        for item in chain:
            price = item.get(price_key)
            if not price:
                continue
            check = can_afford(price, lot_size, budget, 1)
            if check["affordable"] and item.get(liquid_key, True):
                lots = determine_probe_lots(price, lot_size, budget)
                affordable.append({
                    "strike":         item["strike"],
                    "expiry":         item["expiry"],
                    "opt_type":       opt_type,
                    "moneyness":      item.get(f"moneyness_{opt_type.lower()}"),
                    "price":          price,
                    "oi":             item.get(f"{opt_type.lower()}_oi"),
                    "iv":             item.get(f"{opt_type.lower()}_iv"),
                    "delta":          item.get(f"{opt_type.lower()}_delta"),
                    "theta":          item.get(f"{opt_type.lower()}_theta"),
                    "dte":            item.get("dte"),
                    "lots_possible":  min(lots, 2),
                    "capital_needed": check["capital_needed"],
                })

    first_expiry = option_chain[0]["expiry"] if option_chain else ""

    def sort_key(x):
        expiry_order = 0 if x["expiry"] == first_expiry else 1
        moneyness_order = {"ATM": 0, "ITM": 1, "OTM": 2}.get(x.get("moneyness", "OTM"), 2)
        return (expiry_order, moneyness_order)

    affordable.sort(key=sort_key)
    return affordable[:8]


def build_prompt(market_data, technical_data, global_data, news_text,
                 fii_dii_data, budget, tech_report=None, fund_report=None):
    market_data = market_data or {}
    spot  = market_data.get("spot_data", {}).get("spot", "N/A")
    chain = market_data.get("option_chain", [])

    # Align strike pre-filter bias when both specialist analysts agree
    filter_bias = "Neutral"
    if tech_report and fund_report:
        t_bias = tech_report.get("technical_bias", "Neutral")
        f_bias = fund_report.get("fundamental_bias", "Neutral")
        if "Bullish" in str(t_bias) and "Bullish" in str(f_bias):
            filter_bias = "Bullish"
        elif "Bearish" in str(t_bias) and "Bearish" in str(f_bias):
            filter_bias = "Bearish"

    affordable_options = build_affordable_chain_summary(chain, budget, spot, filter_bias)

    affordable_str = "\n".join(
        f"  {o['expiry']} {o['strike']}{o['opt_type']} "
        f"({o.get('moneyness')}) — Price: Rs {o['price']}, "
        f"Delta: {o.get('delta')}, Theta: {o.get('theta')}, IV: {o.get('iv')}, "
        f"Capital Needed: Rs {o['capital_needed']}"
        for o in affordable_options
    ) or "No affordable liquid options found within budget."

    analyst_desk_section = ""
    if tech_report or fund_report:
        analyst_desk_section = f"""
SPECIALIST ANALYST DESK REPORTS:
- Technical Analyst: {json.dumps(tech_report or {}, indent=2)}
- Fundamental/Macro Analyst: {json.dumps(fund_report or {}, indent=2)}
"""

    return f"""MARKET DATA:
{json.dumps(market_data.get("spot_data", {}), indent=2)}
PCR: {market_data.get("pcr")} | Max Pain: {market_data.get("max_pain")}
OI Change Rate (top strikes): {json.dumps((market_data.get("oi_change_rate") or [])[:6])}
Expiry Day: {market_data.get("is_expiry_day")} | Gap Type: {market_data.get("gap_type")}
{analyst_desk_section}
TECHNICAL INDICATORS:
{json.dumps(technical_data, indent=2)}

GLOBAL MACRO DATA:
{json.dumps(global_data, indent=2)}

FII/DII INSTITUTIONAL FLOWS:
{json.dumps(fii_dii_data, indent=2)}

NEWS HEADLINES:
{news_text}

TRADER BUDGET: Rs {budget} | Lot Size: {config.LOT_SIZE_NIFTY}

AFFORDABLE LIQUID OPTIONS:
{affordable_str}

Respond in this exact JSON format only:
{{
  "decision": "TRADE | WAIT | NO_TRADE",
  "bias": "Bullish | Bearish | Neutral",
  "reasoning": "2-3 crisp sentences citing specific levels and data",
  "action": "BUY_CE | BUY_PE | null",
  "strike": 24200,
  "expiry": "12AUG26",
  "entry_range_low": 82.50,
  "entry_range_high": 87.50,
  "stop_loss": 70.13,
  "target": 113.75,
  "spot_trigger": "Execute ONLY IF Nifty breaks above 24250 on 5m candle close",
  "confidence": "High | Medium | Low",
  "lots_suggested": 1,
  "moneyness": "ATM | ITM | OTM",
  "watch_condition": "string or null",
  "check_again_in": "15 min or null",
  "avoid_reason": "string or null",
  "expiry_day_warning": "string or null"
}}"""


def run_trade_agent(market_data, technical_data, global_data, news_text,
                    fii_dii_data, budget, tech_report=None, fund_report=None):
    try:
        client = Together(api_key=config.TOGETHER_API_KEY)
        prompt = build_prompt(
            market_data, technical_data, global_data,
            news_text, fii_dii_data, budget,
            tech_report=tech_report, fund_report=fund_report,
        )

        response = client.chat.completions.create(
            model=config.TOGETHER_MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user",   "content": prompt},
            ],
            temperature=0.2,
            max_tokens=2000,
        )

        raw = (response.choices[0].message.content or "").strip()
        raw = raw.replace("```json", "").replace("```", "").strip()

        start_idx = raw.find("{")
        end_idx   = raw.rfind("}")
        clean_json = raw[start_idx:end_idx + 1] if (start_idx != -1 and end_idx > start_idx) else raw

        try:
            return json.loads(clean_json)
        except json.JSONDecodeError as exc:
            return {
                "decision": "NO_TRADE",
                "reasoning": f"JSON parse error: {exc}. Raw: {raw[:100]}",
                "confidence": "Low",
            }

    except Exception as exc:
        return {
            "decision": "NO_TRADE",
            "reasoning": str(exc),
            "confidence": "Low",
        }
