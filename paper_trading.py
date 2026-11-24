"""
paper_trading.py
Virtual broker for Nifty F&O paper trading. Handles:
  - Simulated order execution (no real capital at risk)
  - Live mark-to-market tracking with step-up trailing stop-loss
  - Manual & AI-suggested SL ratcheting (upward only)
  - Partial profit exits
  - Net-of-cost P&L calculation (brokerage, STT, exchange fees, GST, slippage)
  - Automatic synchronization with `signal_logger` CSV journal and `risk_manager` daily loss tracker
  - Post-exit cooldown enforcement

All state persisted in `config.PAPER_PORTFOLIO_FILE` (`data/paper_portfolio.json`).
"""

import json
import logging
import os
import time
from datetime import datetime, timedelta

import config
from cost_calculator import calculate_trade_cost

logger = logging.getLogger(__name__)


def _now_naive_ist() -> datetime:
    """Return current IST time as naive datetime for consistent timestamp serialization."""
    return config.now_ist().replace(tzinfo=None)


# ── Portfolio Persistence ──

def load_portfolio():
    """Load paper portfolio from disk, initializing default schema if absent."""
    filepath = config.PAPER_PORTFOLIO_FILE
    os.makedirs(os.path.dirname(filepath) or "data", exist_ok=True)

    if os.path.exists(filepath):
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass

    default = {
        "paper_start_date":    None,
        "open_positions":      [],
        "closed_trades":       [],
        "last_exit_timestamp": None,
        "daily_pnl":           {},
    }
    save_portfolio(default)
    return default


def save_portfolio(portfolio):
    """Persist paper portfolio atomically with brief file-lock retry."""
    filepath = config.PAPER_PORTFOLIO_FILE
    os.makedirs(os.path.dirname(filepath) or "data", exist_ok=True)
    for _ in range(5):
        try:
            with open(filepath, "w", encoding="utf-8") as f:
                json.dump(portfolio, f, indent=2, default=str)
            return
        except (PermissionError, IOError):
            time.sleep(0.1)


def generate_trade_id():
    """Generate sequential daily trade ID such as PT-20260810-001."""
    today = _now_naive_ist().strftime("%Y%m%d")
    portfolio = load_portfolio()
    all_trades = portfolio["open_positions"] + portfolio["closed_trades"]
    today_trades = [
        t for t in all_trades
        if t.get("trade_id", "").startswith(f"PT-{today}") and not t.get("trade_id", "").endswith("-P")
    ]
    seq = len(today_trades) + 1
    return f"PT-{today}-{seq:03d}"


# ── Virtual Trade Execution ──

def execute_paper_trade(signal, nifty_spot):
    """Open a virtual position from a validated TRADE signal."""
    portfolio = load_portfolio()

    if portfolio["open_positions"]:
        logger.info("Paper trade skipped: already holding an open position")
        return None

    if is_in_cooldown():
        logger.info("Paper trade skipped: post-exit cooldown active")
        return None

    now = _now_naive_ist()
    if not portfolio["paper_start_date"]:
        portfolio["paper_start_date"] = now.strftime("%Y-%m-%d")

    entry_price = signal.get("entry_range_high") or signal.get("entry_range_low")
    if not entry_price or entry_price <= 0:
        return None

    lots     = signal.get("lots_suggested", 1)
    lot_size = config.LOT_SIZE_NIFTY
    capital  = round(entry_price * lot_size * lots, 2)

    cost_data   = calculate_trade_cost(entry_price, lot_size, lots)
    total_costs = cost_data["total_cost"]
    trade_id    = generate_trade_id()

    trade_record = {
        "trade_id":                 trade_id,
        "entry_timestamp":          now.strftime("%Y-%m-%d %H:%M:%S"),
        "action":                   signal.get("action", ""),
        "strike":                   signal.get("strike"),
        "expiry":                   signal.get("expiry"),
        "entry_price":              entry_price,
        "stop_loss":                signal.get("stop_loss"),
        "target":                   signal.get("target"),
        "current_sl":               signal.get("stop_loss"),
        "lots":                     lots,
        "lot_size":                 lot_size,
        "capital_deployed":         capital,
        "confidence":               signal.get("confidence", "Medium"),
        "entry_reasoning":          signal.get("reasoning", ""),
        "entry_spot":               nifty_spot,
        "spot_trigger":             signal.get("spot_trigger", ""),
        "current_price":            None,
        "current_spot":             None,
        "unrealized_pnl":           None,
        "unrealized_pnl_pct":       None,
        "peak_price":               entry_price,
        "last_checked":             None,
        "exit_timestamp":           None,
        "exit_price":               None,
        "exit_reason":              None,
        "realized_pnl":             None,
        "realized_pnl_after_costs": None,
        "total_costs":              total_costs,
        "trade_duration_min":       None,
        "outcome":                  None,
    }

    portfolio["open_positions"].append(trade_record)
    save_portfolio(portfolio)

    logger.info(
        "Paper trade executed: %s — %s %s %s @ Rs %s",
        trade_id, signal.get("action"), signal.get("strike"), signal.get("expiry"), entry_price,
    )
    return trade_record


# ── Position Updates & Trailing SL ──

def update_position(current_option_price, current_spot):
    """Mark open position to market, ratchet trailing SL, and auto-close on SL/Target hit."""
    portfolio = load_portfolio()
    if not portfolio["open_positions"]:
        return None

    trade = portfolio["open_positions"][0]
    now   = _now_naive_ist().strftime("%Y-%m-%d %H:%M:%S")

    if current_option_price is None:
        trade["last_checked"] = now
        save_portfolio(portfolio)
        return {"status": "OPEN", "trade": trade}

    entry  = trade["entry_price"]
    lots   = trade["lots"]
    lot_sz = trade["lot_size"]

    trade["current_price"]      = current_option_price
    trade["current_spot"]       = current_spot
    trade["unrealized_pnl"]     = round((current_option_price - entry) * lot_sz * lots, 2)
    trade["unrealized_pnl_pct"] = round(((current_option_price - entry) / entry) * 100, 2)
    trade["last_checked"]       = now

    if current_option_price > (trade.get("peak_price") or entry):
        trade["peak_price"] = current_option_price

    apply_trailing_sl(trade)

    if trade.get("current_sl") is not None and current_option_price <= trade["current_sl"]:
        save_portfolio(portfolio)
        closed = close_position("SL_HIT", current_option_price)
        return {"status": "SL_HIT", "trade": closed or trade}

    if trade.get("target") and current_option_price >= trade["target"]:
        save_portfolio(portfolio)
        closed = close_position("TARGET_HIT", current_option_price)
        return {"status": "TARGET_HIT", "trade": closed or trade}

    save_portfolio(portfolio)
    return {"status": "OPEN", "trade": trade}


def apply_trailing_sl(trade_record):
    """Ratchet stop-loss upward based on unrealized gain thresholds (never downward)."""
    entry      = trade_record["entry_price"]
    current    = trade_record.get("current_price")
    current_sl = trade_record.get("current_sl", trade_record["stop_loss"])

    if not current or not entry or entry <= 0:
        return

    gain_pct = (current - entry) / entry
    trigger  = config.TRAILING_SL_TRIGGER
    step     = config.TRAILING_SL_STEP

    if gain_pct >= trigger:
        new_sl = entry
        steps_above = int((gain_pct - trigger) / step) if step > 0 else 0
        for i in range(1, steps_above + 1):
            candidate = round(entry * (1 + i * step), 2)
            if candidate > new_sl:
                new_sl = candidate

        if current_sl is None or new_sl > current_sl:
            trade_record["current_sl"] = new_sl
            logger.info("Trailing SL moved up to Rs %s (was Rs %s)", new_sl, current_sl)


def update_stop_loss(new_sl):
    """Apply an upward stop-loss adjustment (e.g., from AI TRAIL directive)."""
    if not new_sl or new_sl <= 0:
        return None
    portfolio = load_portfolio()
    if not portfolio["open_positions"]:
        return None
    trade = portfolio["open_positions"][0]
    current_sl = trade.get("current_sl") or trade.get("stop_loss") or 0
    if new_sl <= current_sl:
        return trade  # Never lower an active stop-loss
    trade["current_sl"] = round(float(new_sl), 2)
    save_portfolio(portfolio)
    return trade


# ── Position Exit & Partial Booking ──

def close_position(reason, exit_price=None):
    """
    Close the open position, deduct realistic round-trip transaction costs,
    sync outcome to `signals.csv`, and record losses against daily limits.
    """
    portfolio = load_portfolio()
    if not portfolio["open_positions"]:
        return None

    trade = portfolio["open_positions"][0]
    now   = _now_naive_ist()

    if exit_price is None:
        exit_price = trade.get("current_price") or trade["entry_price"]

    entry  = trade["entry_price"]
    lots   = trade["lots"]
    lot_sz = trade["lot_size"]

    realized_pnl = round((exit_price - entry) * lot_sz * lots, 2)

    # calculate_trade_cost already computes full round-trip (entry + exit) charges;
    # evaluate on exit premium so sell-side STT reflects actual exit turnover.
    round_trip_costs = calculate_trade_cost(exit_price, lot_sz, lots)["total_cost"]
    pnl_after        = round(realized_pnl - round_trip_costs, 2)

    try:
        entry_time = datetime.strptime(trade["entry_timestamp"], "%Y-%m-%d %H:%M:%S")
        duration   = round((now - entry_time).total_seconds() / 60, 1)
    except Exception:
        duration = None

    if pnl_after > 0:
        outcome = "WIN"
    elif pnl_after < 0:
        outcome = "LOSS"
    else:
        outcome = "BREAKEVEN"

    trade["exit_timestamp"]           = now.strftime("%Y-%m-%d %H:%M:%S")
    trade["exit_price"]               = exit_price
    trade["exit_reason"]              = reason
    trade["realized_pnl"]             = realized_pnl
    trade["realized_pnl_after_costs"] = pnl_after
    trade["total_costs"]              = round_trip_costs
    trade["trade_duration_min"]       = duration
    trade["outcome"]                  = outcome

    portfolio["closed_trades"].append(trade)
    portfolio["open_positions"] = []
    portfolio["last_exit_timestamp"] = now.strftime("%Y-%m-%d %H:%M:%S")

    today = now.strftime("%Y-%m-%d")
    if today not in portfolio["daily_pnl"]:
        portfolio["daily_pnl"][today] = {"trades": 0, "pnl": 0.0}
    portfolio["daily_pnl"][today]["trades"] += 1
    portfolio["daily_pnl"][today]["pnl"] = round(
        portfolio["daily_pnl"][today]["pnl"] + pnl_after, 2
    )

    save_portfolio(portfolio)

    # Sync trade exit back to CSV signal journal
    try:
        from signal_logger import update_trade_outcome
        update_trade_outcome(trade["trade_id"], trade)
    except Exception as exc:
        logger.warning("Could not sync trade outcome to signal log: %s", exc)

    # Auto-record realized loss toward hard daily loss limit
    if outcome == "LOSS":
        try:
            from risk_manager import auto_record_paper_loss
            auto_record_paper_loss(trade)
        except Exception as exc:
            logger.warning("Could not record paper loss: %s", exc)

    return trade


def partial_exit(exit_pct=None):
    """Book partial profits on `exit_pct` of lots while keeping remainder active."""
    if exit_pct is None:
        exit_pct = config.PARTIAL_EXIT_PCT

    portfolio = load_portfolio()
    if not portfolio["open_positions"]:
        return None

    trade     = portfolio["open_positions"][0]
    lots      = trade["lots"]
    lot_sz    = trade["lot_size"]
    exit_lots = max(1, int(lots * exit_pct))

    if exit_lots >= lots:
        return close_position("PARTIAL_EXIT_FULL")

    exit_price  = trade.get("current_price") or trade["entry_price"]
    entry       = trade["entry_price"]
    partial_pnl = round((exit_price - entry) * lot_sz * exit_lots, 2)
    costs       = calculate_trade_cost(exit_price, lot_sz, exit_lots)["total_cost"]
    pnl_after   = round(partial_pnl - costs, 2)

    partial_record = {
        **trade,
        "trade_id":                 trade["trade_id"] + "-P",
        "lots":                     exit_lots,
        "exit_timestamp":           _now_naive_ist().strftime("%Y-%m-%d %H:%M:%S"),
        "exit_price":               exit_price,
        "exit_reason":              "PARTIAL_EXIT",
        "realized_pnl":             partial_pnl,
        "realized_pnl_after_costs": pnl_after,
        "total_costs":              costs,
        "outcome":                  "WIN" if pnl_after > 0 else ("LOSS" if pnl_after < 0 else "BREAKEVEN"),
    }

    portfolio["closed_trades"].append(partial_record)

    trade["lots"] = lots - exit_lots
    trade["capital_deployed"] = round(entry * lot_sz * trade["lots"], 2)

    save_portfolio(portfolio)
    return partial_record


# ── Portfolio Queries ──

def get_open_position():
    """Return the active open position dict, or None."""
    portfolio = load_portfolio()
    positions = portfolio.get("open_positions", [])
    return positions[0] if positions else None


def get_closed_trades(limit=50):
    """Return the most recent `limit` closed trades (newest first)."""
    portfolio = load_portfolio()
    trades = portfolio.get("closed_trades", [])
    return trades[-limit:][::-1]


def is_in_cooldown():
    """Return True if within `COOLDOWN_AFTER_EXIT_MIN` minutes of the last trade exit."""
    portfolio = load_portfolio()
    last_exit = portfolio.get("last_exit_timestamp")
    if not last_exit:
        return False

    try:
        exit_time = datetime.strptime(last_exit, "%Y-%m-%d %H:%M:%S")
        cooldown  = timedelta(minutes=config.COOLDOWN_AFTER_EXIT_MIN)
        return _now_naive_ist() < exit_time + cooldown
    except Exception:
        return False


def get_todays_paper_pnl():
    """Return today's cumulative net paper P&L in IST."""
    portfolio = load_portfolio()
    today = _now_naive_ist().strftime("%Y-%m-%d")
    return portfolio.get("daily_pnl", {}).get(today, {}).get("pnl", 0.0)


def get_paper_start_date():
    """Return YYYY-MM-DD date of the first virtual trade, or None."""
    return load_portfolio().get("paper_start_date")


def get_total_paper_days():
    """Return elapsed calendar days since paper trading began."""
    start = get_paper_start_date()
    if not start:
        return 0
    try:
        start_date = datetime.strptime(start, "%Y-%m-%d")
        return max(0, (_now_naive_ist() - start_date).days)
    except Exception:
        return 0
