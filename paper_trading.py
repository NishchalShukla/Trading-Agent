"""
paper_trading.py  (v4)
Virtual broker for paper trading. Handles:
  - Simulated order execution (no real money)
  - Position tracking with trailing SL
  - Partial exits
  - Auto P&L calculation
  - Trade journaling
  - Cooldown enforcement

All data persisted in data/paper_portfolio.json.
"""

import json
import os
import time
from datetime import datetime, timedelta

import config
from cost_calculator import calculate_trade_cost


# ── Portfolio Persistence ──

def load_portfolio():
    """Load portfolio from disk. Create default structure if missing."""
    filepath = config.PAPER_PORTFOLIO_FILE
    os.makedirs("data", exist_ok=True)

    if os.path.exists(filepath):
        try:
            with open(filepath, "r") as f:
                return json.load(f)
        except Exception:
            pass

    default = {
        "paper_start_date": None,
        "open_positions":   [],
        "closed_trades":    [],
        "last_exit_timestamp": None,
        "daily_pnl":        {}
    }
    save_portfolio(default)
    return default


def save_portfolio(portfolio):
    """Save portfolio to disk."""
    filepath = config.PAPER_PORTFOLIO_FILE
    os.makedirs("data", exist_ok=True)
    for attempt in range(5):
        try:
            with open(filepath, "w") as f:
                json.dump(portfolio, f, indent=2, default=str)
            return
        except (PermissionError, IOError):
            time.sleep(0.1)


# ── Trade ID Generator ──

def generate_trade_id():
    """Generate a unique trade ID like PT-20260810-001."""
    today = datetime.now().strftime("%Y%m%d")
    portfolio = load_portfolio()
    all_trades = portfolio["open_positions"] + portfolio["closed_trades"]
    today_trades = [
        t for t in all_trades
        if t.get("trade_id", "").startswith(f"PT-{today}")
    ]
    seq = len(today_trades) + 1
    return f"PT-{today}-{seq:03d}"


# ── Virtual Trade Execution ──

def execute_paper_trade(signal, nifty_spot):
    """
    Execute a virtual trade from a TRADE signal.

    Args:
        signal: dict with decision=TRADE, action, strike, expiry,
                entry_range_low/high, stop_loss, target, lots_suggested, confidence, reasoning
        nifty_spot: Current Nifty spot price

    Returns:
        trade_record dict if executed, None if blocked
    """
    portfolio = load_portfolio()

    # Block if already in a position
    if portfolio["open_positions"]:
        print("Paper trade blocked: already holding a position")
        return None

    # Block if in cooldown
    if is_in_cooldown():
        print("Paper trade blocked: cooldown active")
        return None

    # Set paper start date on first trade
    if not portfolio["paper_start_date"]:
        portfolio["paper_start_date"] = datetime.now().strftime("%Y-%m-%d")

    entry_price = signal.get("entry_range_high") or signal.get("entry_range_low")
    if not entry_price or entry_price <= 0:
        return None

    lots     = signal.get("lots_suggested", 1)
    lot_size = config.LOT_SIZE_NIFTY
    capital  = round(entry_price * lot_size * lots, 2)

    # Estimate costs
    cost_data    = calculate_trade_cost(entry_price, lot_size, lots)
    total_costs  = cost_data["total_cost"]

    trade_id = generate_trade_id()

    trade_record = {
        "trade_id":           trade_id,
        "entry_timestamp":    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "action":             signal.get("action", ""),
        "strike":             signal.get("strike"),
        "expiry":             signal.get("expiry"),
        "entry_price":        entry_price,
        "stop_loss":          signal.get("stop_loss"),
        "target":             signal.get("target"),
        "current_sl":         signal.get("stop_loss"),
        "lots":               lots,
        "lot_size":           lot_size,
        "capital_deployed":   capital,
        "confidence":         signal.get("confidence", "Medium"),
        "entry_reasoning":    signal.get("reasoning", ""),
        "entry_spot":         nifty_spot,
        "spot_trigger":       signal.get("spot_trigger", ""),
        # Updated on each refresh:
        "current_price":      None,
        "current_spot":       None,
        "unrealized_pnl":     None,
        "unrealized_pnl_pct": None,
        "peak_price":         entry_price,
        "last_checked":       None,
        # Filled on exit:
        "exit_timestamp":     None,
        "exit_price":         None,
        "exit_reason":        None,
        "realized_pnl":       None,
        "realized_pnl_after_costs": None,
        "total_costs":        total_costs,
        "trade_duration_min": None,
        "outcome":            None
    }

    portfolio["open_positions"].append(trade_record)
    save_portfolio(portfolio)

    print(f"📝 Paper trade executed: {trade_id} — {signal.get('action')} "
          f"{signal.get('strike')} {signal.get('expiry')} @ Rs {entry_price}")

    return trade_record


# ── Position Updates ──

def update_position(current_option_price, current_spot):
    """
    Called on every refresh to update the open position.

    Returns:
        dict: {"status": "OPEN"|"SL_HIT"|"TARGET_HIT", "trade": updated_record}
        None if no open position
    """
    portfolio = load_portfolio()
    if not portfolio["open_positions"]:
        return None

    trade = portfolio["open_positions"][0]
    now   = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if current_option_price is None:
        trade["last_checked"] = now
        save_portfolio(portfolio)
        return {"status": "OPEN", "trade": trade}

    entry  = trade["entry_price"]
    lots   = trade["lots"]
    lot_sz = trade["lot_size"]

    # Update current state
    trade["current_price"]      = current_option_price
    trade["current_spot"]       = current_spot
    trade["unrealized_pnl"]     = round((current_option_price - entry) * lot_sz * lots, 2)
    trade["unrealized_pnl_pct"] = round(((current_option_price - entry) / entry) * 100, 2)
    trade["last_checked"]       = now

    # Track peak for trailing
    if current_option_price > (trade.get("peak_price") or entry):
        trade["peak_price"] = current_option_price

    # Apply trailing SL
    apply_trailing_sl(trade)

    # Check SL hit
    if current_option_price <= trade["current_sl"]:
        save_portfolio(portfolio)
        close_position("SL_HIT", current_option_price)
        return {"status": "SL_HIT", "trade": trade}

    # Check target hit
    if trade.get("target") and current_option_price >= trade["target"]:
        save_portfolio(portfolio)
        close_position("TARGET_HIT", current_option_price)
        return {"status": "TARGET_HIT", "trade": trade}

    save_portfolio(portfolio)
    return {"status": "OPEN", "trade": trade}


def apply_trailing_sl(trade_record):
    """
    Move SL up based on unrealized gain thresholds.
    SL only ever moves UP, never down.
    """
    entry     = trade_record["entry_price"]
    current   = trade_record.get("current_price")
    current_sl = trade_record.get("current_sl", trade_record["stop_loss"])

    if not current or not entry or entry <= 0:
        return

    gain_pct = (current - entry) / entry

    trigger = config.TRAILING_SL_TRIGGER
    step    = config.TRAILING_SL_STEP

    if gain_pct >= trigger:
        # Start trailing: at minimum, move SL to breakeven
        new_sl = entry

        # For each additional step above trigger, lock more profit
        steps_above = int((gain_pct - trigger) / step) if step > 0 else 0
        for i in range(1, steps_above + 1):
            lock_pct = i * step
            candidate = round(entry * (1 + lock_pct), 2)
            if candidate > new_sl:
                new_sl = candidate

        # SL only goes up
        if new_sl > current_sl:
            trade_record["current_sl"] = new_sl
            print(f"📈 Trailing SL moved to Rs {new_sl} (was Rs {current_sl})")


# ── Close Position ──

def close_position(reason, exit_price=None):
    """
    Close the open position and move to closed_trades.

    Args:
        reason: "SL_HIT", "TARGET_HIT", "MANUAL_EXIT", "TRAIL_SL_HIT", "AI_EXIT"
        exit_price: If None, uses last known current_price
    """
    portfolio = load_portfolio()
    if not portfolio["open_positions"]:
        return None

    trade = portfolio["open_positions"][0]
    now   = datetime.now()

    if exit_price is None:
        exit_price = trade.get("current_price") or trade["entry_price"]

    entry    = trade["entry_price"]
    lots     = trade["lots"]
    lot_sz   = trade["lot_size"]

    # Calculate P&L
    realized_pnl = round((exit_price - entry) * lot_sz * lots, 2)

    # Calculate exit costs
    exit_costs    = calculate_trade_cost(exit_price, lot_sz, lots)
    entry_costs   = trade.get("total_costs", 0)
    total_costs   = round(entry_costs + exit_costs["total_cost"], 2)
    pnl_after     = round(realized_pnl - total_costs, 2)

    # Trade duration
    try:
        entry_time = datetime.strptime(trade["entry_timestamp"], "%Y-%m-%d %H:%M:%S")
        duration   = round((now - entry_time).total_seconds() / 60, 1)
    except Exception:
        duration = None

    # Outcome
    if pnl_after > 0:
        outcome = "WIN"
    elif pnl_after < 0:
        outcome = "LOSS"
    else:
        outcome = "BREAKEVEN"

    # Update trade record
    trade["exit_timestamp"]          = now.strftime("%Y-%m-%d %H:%M:%S")
    trade["exit_price"]              = exit_price
    trade["exit_reason"]             = reason
    trade["realized_pnl"]            = realized_pnl
    trade["realized_pnl_after_costs"] = pnl_after
    trade["total_costs"]             = total_costs
    trade["trade_duration_min"]      = duration
    trade["outcome"]                 = outcome

    # Move to closed
    portfolio["closed_trades"].append(trade)
    portfolio["open_positions"] = []
    portfolio["last_exit_timestamp"] = now.strftime("%Y-%m-%d %H:%M:%S")

    # Update daily P&L
    today = now.strftime("%Y-%m-%d")
    if today not in portfolio["daily_pnl"]:
        portfolio["daily_pnl"][today] = {"trades": 0, "pnl": 0.0}
    portfolio["daily_pnl"][today]["trades"] += 1
    portfolio["daily_pnl"][today]["pnl"]    = round(
        portfolio["daily_pnl"][today]["pnl"] + pnl_after, 2
    )

    save_portfolio(portfolio)

    emoji = "✅" if outcome == "WIN" else "❌"
    print(f"{emoji} Paper trade closed: {trade['trade_id']} — {reason} — "
          f"P&L: Rs {pnl_after} ({outcome})")

    # Auto-record loss for daily limit tracking
    if outcome == "LOSS":
        try:
            from risk_manager import auto_record_paper_loss
            auto_record_paper_loss(trade)
        except Exception as e:
            print(f"Warning: could not record paper loss: {e}")

    return trade


def partial_exit(exit_pct=None):
    """
    Exit a percentage of the position.
    Creates a partial record in closed_trades, reduces lots in open position.
    """
    if exit_pct is None:
        exit_pct = config.PARTIAL_EXIT_PCT

    portfolio = load_portfolio()
    if not portfolio["open_positions"]:
        return None

    trade    = portfolio["open_positions"][0]
    lots     = trade["lots"]
    lot_sz   = trade["lot_size"]
    exit_lots = max(1, int(lots * exit_pct))

    if exit_lots >= lots:
        # Full exit
        return close_position("PARTIAL_EXIT_FULL")

    exit_price = trade.get("current_price") or trade["entry_price"]
    entry      = trade["entry_price"]

    # Create partial trade record
    partial_pnl = round((exit_price - entry) * lot_sz * exit_lots, 2)
    costs       = calculate_trade_cost(exit_price, lot_sz, exit_lots)

    partial_record = {
        **trade,
        "trade_id":                trade["trade_id"] + "-P",
        "lots":                    exit_lots,
        "exit_timestamp":          datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "exit_price":              exit_price,
        "exit_reason":             "PARTIAL_EXIT",
        "realized_pnl":            partial_pnl,
        "realized_pnl_after_costs": round(partial_pnl - costs["total_cost"], 2),
        "total_costs":             costs["total_cost"],
        "outcome":                 "WIN" if partial_pnl > 0 else "LOSS"
    }

    portfolio["closed_trades"].append(partial_record)

    # Reduce open position lots
    trade["lots"] = lots - exit_lots
    trade["capital_deployed"] = round(entry * lot_sz * trade["lots"], 2)

    save_portfolio(portfolio)
    print(f"🔄 Partial exit: {exit_lots} lot(s) at Rs {exit_price}")
    return partial_record


# ── Query Functions ──

def get_open_position():
    """Returns the current open position dict, or None."""
    portfolio = load_portfolio()
    positions = portfolio.get("open_positions", [])
    return positions[0] if positions else None


def get_closed_trades(limit=50):
    """Returns the last N closed trades, most recent first."""
    portfolio = load_portfolio()
    trades = portfolio.get("closed_trades", [])
    return trades[-limit:][::-1]


def is_in_cooldown():
    """
    Returns True if within COOLDOWN_AFTER_EXIT_MIN minutes of the last exit.
    """
    portfolio = load_portfolio()
    last_exit = portfolio.get("last_exit_timestamp")
    if not last_exit:
        return False

    try:
        exit_time = datetime.strptime(last_exit, "%Y-%m-%d %H:%M:%S")
        cooldown  = timedelta(minutes=config.COOLDOWN_AFTER_EXIT_MIN)
        return datetime.now() < exit_time + cooldown
    except Exception:
        return False


def get_todays_paper_pnl():
    """Returns today's total paper P&L."""
    portfolio = load_portfolio()
    today = datetime.now().strftime("%Y-%m-%d")
    day_data = portfolio.get("daily_pnl", {}).get(today, {})
    return day_data.get("pnl", 0.0)


def get_paper_start_date():
    """Returns the date paper trading started, or None."""
    portfolio = load_portfolio()
    return portfolio.get("paper_start_date")


def get_total_paper_days():
    """Returns number of days since paper trading started."""
    start = get_paper_start_date()
    if not start:
        return 0
    try:
        start_date = datetime.strptime(start, "%Y-%m-%d")
        return (datetime.now() - start_date).days
    except Exception:
        return 0
