"""
agents/technical_agent.py
Technical Analyst Agent — focused on price action, chart indicators, OI change,
and identifying explicit BREAKOUT / BREAKDOWN trigger zones.
Runs in PARALLEL with fundamental_agent.py via asyncio in ai_signal.py.
"""

import json
from together import Together
import config


SYSTEM_PROMPT = """You are an expert Nifty technical analyst on an institutional desk.
Analyze the provided market data and respond in JSON only.

CRITICAL INSTRUCTIONS:
1. DO NOT recommend immediate entry if price is consolidating between Support and Resistance.
2. Clearly identify explicit BREAKOUT / BREAKDOWN levels (Spot Trigger Levels).
3. Evaluate OI changes to classify market action (Long Buildup, Short Buildup, Short Covering, Long Unwinding).
4. Be concise and eliminate filler text."""


def build_prompt(technical_data, market_data):
    spot     = market_data.get("spot_data", {})
    prev     = market_data.get("prev_ohlc", {})
    oi_chg   = market_data.get("oi_change_rate", [])
    pcr      = market_data.get("pcr")
    max_pain = market_data.get("max_pain")

    # Summarise top OI change strikes (active buildup right now)
    top_oi = sorted(
        [s for s in oi_chg if s.get("ce_oi_change") or s.get("pe_oi_change")],
        key=lambda x: abs((x.get("ce_oi_change") or 0) + (x.get("pe_oi_change") or 0)),
        reverse=True
    )[:3]
    oi_summary = ", ".join(
        f"{s['strike']} CE+{s.get('ce_oi_change',0)}/PE+{s.get('pe_oi_change',0)}"
        for s in top_oi
    ) or "No active OI change"

    patterns = technical_data.get("candle_patterns", []) if technical_data else []

    prompt = f"""TECHNICAL DATA:
Spot: {spot.get('spot')} | Prev Close: {spot.get('prev_close')} | Change: {spot.get('change_pct')}%
Prev Day H/L/C: {prev.get('prev_high')}/{prev.get('prev_low')}/{prev.get('prev_close')}
RSI(14): {technical_data.get('rsi_5m') if technical_data else 'N/A'}
EMA20: {technical_data.get('ema_20_5m') if technical_data else 'N/A'} | EMA50: {technical_data.get('ema_50_5m') if technical_data else 'N/A'}
Trend 5m: {technical_data.get('trend_5m') if technical_data else 'N/A'} | Trend 15m: {technical_data.get('trend_15m') if technical_data else 'N/A'}
Support: {technical_data.get('support_5m') if technical_data else 'N/A'} | Resistance: {technical_data.get('resistance_5m') if technical_data else 'N/A'}
Candle Patterns: {', '.join(patterns)}
PCR: {pcr} | Max Pain: {max_pain}
Active OI Building Now: {oi_summary}
Time Context: {technical_data.get('time_context', {}).get('period') if technical_data else 'N/A'} — {technical_data.get('time_context', {}).get('reliability') if technical_data else ''}

Respond in this JSON format only:
{{
  "technical_bias": "Bullish/Bearish/Neutral - Consolidation",
  "confidence": "High/Medium/Low",
  "key_observation": "one concise sentence explaining technical setup",
  "support_level": number,
  "resistance_level": number,
  "bullish_trigger_level": "e.g., Break above 24080 or N/A",
  "bearish_trigger_level": "e.g., Break below 23980 or N/A",
  "entry_timing": "Enter now on confirmed breakout/Wait for breakout trigger/Avoid"
}}"""
    return prompt


def run_technical_agent(technical_data, market_data):
    """Call Together AI for technical analysis. Returns parsed dict."""
    try:
        client = Together(api_key=config.TOGETHER_API_KEY)
        prompt = build_prompt(technical_data, market_data)

        response = client.chat.completions.create(
            model=config.TOGETHER_MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user",   "content": prompt}
            ],
            temperature=0.2,
            max_tokens=500
        )

        raw = (response.choices[0].message.content or "").strip()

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
            "technical_bias": "Unavailable",
            "confidence": "Low",
            "key_observation": "Technical agent parse error",
            "support_level": None,
            "resistance_level": None,
            "bullish_trigger_level": "N/A",
            "bearish_trigger_level": "N/A",
            "entry_timing": "Wait for breakout"
        }
    except Exception as e:
        return {
            "technical_bias": "Unavailable",
            "confidence": "Low",
            "key_observation": str(e),
            "support_level": None,
            "resistance_level": None,
            "bullish_trigger_level": "N/A",
            "bearish_trigger_level": "N/A",
            "entry_timing": "Wait for breakout"
        }