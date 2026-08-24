import json
from together import Together
import config

SYSTEM_PROMPT = """You are a senior Nifty F&O position manager. You are evaluating an ACTIVE trade.

RULES:
1. HOLD — Trade thesis intact, price moving favorably or flat. Keep current SL.
2. WAIT — Position just entered, too early to judge. No action.
3. TRAIL — Price moved significantly in favor (>15%). Recommend new higher SL to lock profits.
4. PARTIAL_EXIT — Price near first target (>20% gain). Recommend exiting 50% to lock profits.
5. EXIT — Original thesis broken (key support/resistance violated), adverse reversal pattern, or SL about to be hit.
6. NEVER recommend a new opposite trade. Only manage the existing position.
7. Calculate current_pnl_pct = ((current_price - entry_price) / entry_price) * 100

Respond strictly in JSON format."""

def build_position_prompt(position, market_data, technical_data, current_option_price):
    prompt = f"""POSITION DETAILS:
{json.dumps(position, indent=2)}

CURRENT OPTION PRICE: {current_option_price}

MARKET DATA:
{json.dumps(market_data.get("spot_data", {}), indent=2)}

TECHNICAL DATA:
{json.dumps(technical_data, indent=2)}

Respond in this exact JSON format only:
{{
  "directive": "HOLD | WAIT | TRAIL | PARTIAL_EXIT | EXIT",
  "reasoning": "2-3 sentences explaining why",
  "urgency": "Immediate | On next candle close | End of day",
  "new_sl": 95.50,
  "trail_reason": "string or null",
  "exit_pct": 50,
  "exit_reason": "string or null",
  "current_pnl_pct": 8.5,
  "thesis_intact": true
}}"""
    return prompt

def run_position_agent(position, market_data, technical_data, current_option_price):
    try:
        client = Together(api_key=config.TOGETHER_API_KEY)
        prompt = build_position_prompt(position, market_data, technical_data, current_option_price)

        response = client.chat.completions.create(
            model=config.TOGETHER_MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user",   "content": prompt}
            ],
            temperature=0.2,
            max_tokens=800
        )

        raw = response.choices[0].message.content
        if raw is None:
            raw = ""
        raw = raw.replace("```json", "").replace("```", "").strip()

        start_idx = raw.find('{')
        end_idx = raw.rfind('}')

        if start_idx != -1 and end_idx != -1:
            clean_json = raw[start_idx:end_idx + 1]
        else:
            clean_json = raw

        try:
            return json.loads(clean_json)
        except json.JSONDecodeError as e:
            return {
                "directive": "HOLD",
                "reasoning": f"JSON parse error: {e}. Raw: {raw[:100]}",
                "urgency": "None"
            }

    except Exception as e:
        return {
            "directive": "HOLD",
            "reasoning": "Agent error: " + str(e),
            "urgency": "End of day",
            "thesis_intact": True
        }
