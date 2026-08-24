"""
agents/research_agent.py
Senior Nifty F&O Research Analyst Agent.
Synthesises Technical and Fundamental reports, scans affordable options,
and generates either:
  1. A Conditional Trigger Trade setup with Watchlist Strike (when searching for entry)
  2. A Position Directive (HOLD / EXIT NOW / TIGHTEN SL) when holding an active trade
"""

import json
from together import Together
import config
from cost_calculator import determine_probe_lots, can_afford
from greeks_calculator import enrich_chain_with_greeks


SYSTEM_PROMPT = """You are a senior institutional Nifty F&O research analyst on a SEBI-compliant trading desk.
Your objective is to protect trading capital first and seek asymmetric risk-reward setups second.

CRITICAL DIRECTIVES:
1. DUAL MODE SYSTEM:
   - IF TRADER IS HOLDING A POSITION: Focus EXCLUSIVELY on managing that trade. Output 'Hold Position', 'Exit Now', or 'Tighten SL'. DO NOT recommend a new opposite trade.
   - IF TRADER HAS NO POSITION: Output 'Buy CE', 'Buy PE', or 'No Trade / Wait for Breakout'.

2. ALWAYS SPECIFY A WATCHLIST CONTRACT & TRIGGER LEVEL (NO NULL STRIKES):
   - Even if Nifty is currently consolidating, DO NOT output null strikes/expiries.
   - Select the single best ATM/liquid option contract for the potential move and set an EXPLICIT "spot_trigger_level" (e.g., "Buy 23800 CE ONLY IF Nifty Spot breaks and holds above 23,850 on a 5m candle").

3. POSITION SIZING (1-LOT PROBE RULE):
   - Always default "lots_suggested" to 1 lot (probe position).
   - Only suggest 2 lots if confidence is "High" and budget allows a 25% cash buffer. Never suggest more than 2 lots.

Respond strictly in JSON format."""


def build_affordable_chain_summary(option_chain, budget, spot, bias):
    """
    Pre-filter the option chain to show only liquid, affordable options.
    When bias is Neutral, scans BOTH CE and PE chains to prepare for either breakout direction.
    """
    lot_size = config.LOT_SIZE_NIFTY  # 65 for Nifty 50
    chain = enrich_chain_with_greeks(option_chain, spot)

    affordable = []
    
    # Dual-side scanning logic for range-bound/neutral market conditions
    if "Bullish" in bias:
        opt_types = ["CE"]
    elif "Bearish" in bias:
        opt_types = ["PE"]
    else:
        opt_types = ["CE", "PE"]

    for opt_type in opt_types:
        price_key = f"{opt_type.lower()}_price"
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
                    "capital_needed": check["capital_needed"]
                })

    # Sort: Prefer current expiry, then ATM, ITM
    def sort_key(x):
        expiry_order = 0 if x["expiry"] == (option_chain[0]["expiry"] if option_chain else "") else 1
        moneyness_order = {"ATM": 0, "ITM": 1, "OTM": 2}.get(x.get("moneyness", "OTM"), 2)
        return (expiry_order, moneyness_order)

    affordable.sort(key=sort_key)
    return affordable[:8]  # Top 8 options across CE/PE


def build_prompt(tech_report, fund_report, market_data, budget, technical_data=None, current_position=None):    
    spot     = market_data.get("spot_data", {}).get("spot", "N/A")
    chain    = market_data.get("option_chain", [])
    is_exp   = market_data.get("is_expiry_day", False)
    gap      = market_data.get("gap_type", "No gap")
    max_pain = market_data.get("max_pain")
    pcr      = market_data.get("pcr")

    time_ctx = technical_data.get("time_context", {}) if technical_data else {}
    time_period = time_ctx.get("period", "Unknown")
    time_reliability = time_ctx.get("reliability", "Unknown")

    position_context = ""
    if current_position and current_position.get("status") != "No open position":
        opt_type = "CE" if "CE" in current_position["status"] else "PE"
        position_context = f"""
=====================================================
CRITICAL CONTEXT — ACTIVE TRADE IN PROGRESS:
The trader is currently HOLDING: {current_position.get('strike')} {opt_type}
Bought at Entry Price: Rs {current_position.get('entry')}

YOUR DIRECTIVE FOR THIS REFRESH:
Do NOT issue a new trade signal. Evaluate the holding position:
1. 'Hold Position': If technical trend remains intact.
2. 'Exit Now': If key support broke or momentum reversed.
3. 'Tighten SL': If in profit and trailing stop-loss is recommended.
=====================================================
"""

    tech_bias = tech_report.get("technical_bias", "Neutral")
    fund_bias = fund_report.get("fundamental_bias", "Neutral")
    combined_bias = tech_bias if tech_bias == fund_bias else "Neutral"
    filter_bias = combined_bias if combined_bias != "Neutral" else tech_bias

    affordable_options = build_affordable_chain_summary(chain, budget, spot, filter_bias)

    affordable_str = "\n".join(
        f"  {o['expiry']} {o['strike']}{o['opt_type']} "
        f"({o.get('moneyness')}) — Price: Rs {o['price']}, "
        f"Delta: {o.get('delta')}, Theta: {o.get('theta')}, IV: {o.get('iv')}, "
        f"Capital Needed: Rs {o['capital_needed']}"
        for o in affordable_options
    ) or "No affordable liquid options found within budget."

    lot_size = config.LOT_SIZE_NIFTY

    prompt = f"""TECHNICAL ANALYST REPORT:
Bias: {tech_report.get('technical_bias')} ({tech_report.get('confidence')} confidence)
Key Observation: {tech_report.get('key_observation')}
Support: {tech_report.get('support_level')} | Resistance: {tech_report.get('resistance_level')}
Bullish Trigger Level: {tech_report.get('bullish_trigger_level')}
Bearish Trigger Level: {tech_report.get('bearish_trigger_level')}
Entry Timing: {tech_report.get('entry_timing')}

FUNDAMENTAL ANALYST REPORT:
Bias: {fund_report.get('fundamental_bias')} ({fund_report.get('confidence')} confidence)
Key Observation: {fund_report.get('key_observation')}
VIX Note: {fund_report.get('vix_note')}

MARKET CONTEXT:
Nifty Spot: {spot} | PCR: {pcr} | Max Pain: {max_pain}
Gap: {gap} | Expiry Day: {is_exp}
Session Time Context: {time_period} ({time_reliability})
{position_context}

TRADER BUDGET: Rs {budget} | Lot Size: {lot_size}

AFFORDABLE OPTIONS:
{affordable_str}

INSTRUCTIONS:
1. If holding an active position, evaluate HOLD/EXIT/TIGHTEN SL.
2. IF NO POSITION:
   - Select the single best ATM option from the AFFORDABLE OPTIONS list above.
   - Set "recommended_action" to "Buy CE" or "Buy PE".
   - Set "spot_trigger_level" to the exact Nifty Spot level required to trigger the trade (e.g., "Execute ONLY IF Nifty Spot breaks above 23,850").
   - VERY IMPORTANT: "entry_range_low" and "entry_range_high" MUST be the actual OPTION PREMIUM price (e.g., 85.50), NOT the Nifty Spot price. Extract this directly from the "Price:" field in the Affordable Options list.
3. Default 'lots_suggested' to 1 lot.

Respond in this exact JSON format only:
{{
  "bias": "Bullish/Bearish/Neutral - Consolidation",
  "recommended_action": "Buy CE/Buy PE/No Trade/Hold Position/Exit Now/Tighten SL",
  "reasoning": "2-3 crisp sentences citing technical/fundamental levels",
  "spot_trigger_level": "e.g., Execute ONLY IF Nifty Spot breaks above 23,850 or N/A",
  "expiry": "DDMMMYY (e.g. 28JUL26)",
  "strike": number,
  "moneyness": "ATM/ITM/OTM",
  "entry_range_low": number,
  "entry_range_high": number,
  "stop_loss": number,
  "target": number,
  "lots_suggested": 1,
  "confidence": "High/Medium/Low",
  "expiry_day_warning": "string or null"
}}"""
    return prompt


def run_research_agent(tech_report, fund_report, market_data, budget, technical_data=None, current_position=None):
    """Synthesises analyst reports into an actionable trading directive."""
    try:
        client = Together(api_key=config.TOGETHER_API_KEY)
        prompt = build_prompt(tech_report, fund_report, market_data, budget, technical_data, current_position)

        response = client.chat.completions.create(
            model=config.TOGETHER_MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user",   "content": prompt}
            ],
            temperature=0.2,
            max_tokens=1500
        )

        raw = response.choices[0].message.content.strip()
        raw = raw.replace("```json", "").replace("```", "").strip()

        start_idx = raw.find('{')
        end_idx = raw.rfind('}')

        if start_idx != -1 and end_idx != -1:
            clean_json = raw[start_idx:end_idx + 1]
        else:
            clean_json = raw

        return json.loads(clean_json)

    except json.JSONDecodeError:
        return {
            "bias": "Unavailable",
            "confidence": "Low",
            "recommended_action": "No Trade",
            "reasoning": "Research agent parse error — retry refresh",
            "strike": None,
            "expiry": None
        }
    except Exception as e:
        return {
            "bias": "Unavailable",
            "confidence": "Low",
            "recommended_action": "No Trade",
            "reasoning": str(e),
            "strike": None,
            "expiry": None
        }