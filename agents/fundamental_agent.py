"""
agents/fundamental_agent.py
Fundamental & Macro Analyst Agent — evaluates global equity cues, crude oil,
Dollar Index (DXY), India VIX, NSE FII/DII institutional flows, and market news.
Runs concurrently with technical_agent.py in Multi-Agent Desk mode.
"""

import json
from together import Together
import config


SYSTEM_PROMPT = """You are a sharp macro and fundamental analyst for Indian equity markets.
Analyse the given global and institutional flow data and respond strictly in JSON only. Be concise."""


def build_prompt(global_data, news_text, fii_dii_data):
    us    = global_data.get("us_markets", {}) if global_data else {}
    crude = global_data.get("crude_oil", {}) if global_data else {}
    dxy   = global_data.get("dollar_index", {}) if global_data else {}
    vix   = global_data.get("india_vix", {}) if global_data else {}

    us_summary = " | ".join(
        f"{k}: {v.get('close')} ({v.get('change_pct')}%)"
        for k, v in (us or {}).items()
    ) or "Unavailable"

    if fii_dii_data:
        fii_text = (
            f"FII net: Rs {fii_dii_data.get('fii_net_cr')} Cr — {fii_dii_data.get('fii_bias')}\n"
            f"DII net: Rs {fii_dii_data.get('dii_net_cr')} Cr — {fii_dii_data.get('dii_bias')}\n"
            f"Combined: {fii_dii_data.get('combined_note')}"
        )
    else:
        fii_text = "FII/DII data unavailable"

    return f"""GLOBAL AND MACRO DATA:
US Markets: {us_summary}
Crude oil: {crude.get('price')} USD ({crude.get('change_pct')}%) — {crude.get('note', '')}
Dollar index: {dxy.get('value')} ({dxy.get('change_pct')}%) — {dxy.get('note', '')}
India VIX: {vix.get('value')} — {vix.get('interpretation')}

FII/DII INSTITUTIONAL FLOW:
{fii_text}

MARKET NEWS:
{news_text}

Respond in this JSON only:
{{
  "fundamental_bias": "Bullish/Bearish/Neutral",
  "confidence": "High/Medium/Low",
  "key_observation": "one sentence — most important macro signal",
  "vix_note": "one sentence on VIX implication for option premium",
  "fii_note": "one sentence on institutional flow implication"
}}"""


def run_fundamental_agent(global_data, news_text, fii_dii_data):
    """Call Together AI for fundamental/macro analysis and return parsed dict."""
    try:
        client = Together(api_key=config.TOGETHER_API_KEY)
        prompt = build_prompt(global_data, news_text, fii_dii_data)

        response = client.chat.completions.create(
            model=config.TOGETHER_MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user",   "content": prompt},
            ],
            temperature=0.2,
            max_tokens=800,
        )

        raw = (response.choices[0].message.content or "").strip()
        raw = raw.replace("```json", "").replace("```", "").strip()

        start_idx = raw.find("{")
        end_idx   = raw.rfind("}")
        clean_json = raw[start_idx:end_idx + 1] if (start_idx != -1 and end_idx > start_idx) else raw

        return json.loads(clean_json)

    except json.JSONDecodeError:
        return {
            "fundamental_bias": "Unavailable",
            "confidence": "Low",
            "key_observation": "Fundamental agent JSON parse error",
            "vix_note": "",
            "fii_note": "",
        }
    except Exception as exc:
        return {
            "fundamental_bias": "Unavailable",
            "confidence": "Low",
            "key_observation": str(exc),
            "vix_note": "",
            "fii_note": "",
        }
