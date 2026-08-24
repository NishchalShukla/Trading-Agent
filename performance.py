"""
performance.py  (v4)
Trading performance analytics — calculates metrics from paper trading history.
Provides equity curve, win rate, drawdown, and readiness assessment.
"""

from datetime import datetime
import config


def calculate_metrics(closed_trades):
    """
    Calculate comprehensive trading performance metrics.

    Args:
        closed_trades: List of closed trade record dicts from paper_trading

    Returns:
        dict with all performance metrics
    """
    if not closed_trades:
        return {
            "total_trades": 0, "wins": 0, "losses": 0,
            "win_rate": 0.0, "avg_winner": 0.0, "avg_loser": 0.0,
            "profit_factor": 0.0, "total_pnl": 0.0,
            "total_pnl_after_costs": 0.0, "max_drawdown": 0.0,
            "max_drawdown_pct": 0.0, "max_consecutive_wins": 0,
            "max_consecutive_losses": 0, "avg_trade_duration_min": 0.0,
            "expectancy": 0.0, "best_trade": 0.0, "worst_trade": 0.0
        }

    total   = len(closed_trades)
    winners = [t for t in closed_trades if t.get("outcome") == "WIN"]
    losers  = [t for t in closed_trades if t.get("outcome") == "LOSS"]

    wins   = len(winners)
    losses = len(losers)

    # P&L sums
    pnl_values      = [t.get("realized_pnl", 0) or 0 for t in closed_trades]
    pnl_after_costs = [t.get("realized_pnl_after_costs", 0) or 0 for t in closed_trades]

    gross_profit = sum(p for p in pnl_after_costs if p > 0)
    gross_loss   = abs(sum(p for p in pnl_after_costs if p < 0))

    avg_winner = round(gross_profit / wins, 2)  if wins   > 0 else 0.0
    avg_loser  = round(gross_loss / losses, 2)   if losses > 0 else 0.0

    profit_factor = round(gross_profit / gross_loss, 2) if gross_loss > 0 else float("inf") if gross_profit > 0 else 0.0

    # Drawdown
    equity_curve = []
    cumulative   = 0.0
    peak_equity  = 0.0
    max_dd       = 0.0

    for t in closed_trades:
        pnl = t.get("realized_pnl_after_costs", 0) or 0
        cumulative += pnl
        equity_curve.append(cumulative)
        if cumulative > peak_equity:
            peak_equity = cumulative
        dd = peak_equity - cumulative
        if dd > max_dd:
            max_dd = dd

    max_dd_pct = round((max_dd / peak_equity) * 100, 2) if peak_equity > 0 else 0.0

    # Consecutive wins/losses
    max_con_w, max_con_l = 0, 0
    cur_w, cur_l = 0, 0
    for t in closed_trades:
        if t.get("outcome") == "WIN":
            cur_w += 1
            cur_l = 0
            max_con_w = max(max_con_w, cur_w)
        elif t.get("outcome") == "LOSS":
            cur_l += 1
            cur_w = 0
            max_con_l = max(max_con_l, cur_l)
        else:
            cur_w = 0
            cur_l = 0

    # Duration
    durations = [t.get("trade_duration_min", 0) or 0 for t in closed_trades if t.get("trade_duration_min")]
    avg_dur   = round(sum(durations) / len(durations), 1) if durations else 0.0

    total_pnl       = round(sum(pnl_values), 2)
    total_pnl_after = round(sum(pnl_after_costs), 2)
    expectancy      = round(total_pnl_after / total, 2) if total > 0 else 0.0

    return {
        "total_trades":           total,
        "wins":                   wins,
        "losses":                 losses,
        "win_rate":               round((wins / total) * 100, 1) if total > 0 else 0.0,
        "avg_winner":             avg_winner,
        "avg_loser":              avg_loser,
        "profit_factor":          profit_factor,
        "total_pnl":              total_pnl,
        "total_pnl_after_costs":  total_pnl_after,
        "max_drawdown":           round(max_dd, 2),
        "max_drawdown_pct":       max_dd_pct,
        "max_consecutive_wins":   max_con_w,
        "max_consecutive_losses": max_con_l,
        "avg_trade_duration_min": avg_dur,
        "expectancy":             expectancy,
        "best_trade":             round(max(pnl_after_costs), 2) if pnl_after_costs else 0.0,
        "worst_trade":            round(min(pnl_after_costs), 2) if pnl_after_costs else 0.0
    }


def generate_equity_curve(closed_trades):
    """
    Generate cumulative P&L curve data for charting.

    Returns:
        list of dicts: [{"trade_num": 1, "timestamp": "...", "cumulative_pnl": 450.0}]
    """
    if not closed_trades:
        return []

    curve      = []
    cumulative = 0.0

    for i, t in enumerate(closed_trades, 1):
        pnl = t.get("realized_pnl_after_costs", 0) or 0
        cumulative += pnl
        curve.append({
            "trade_num":      i,
            "timestamp":      t.get("exit_timestamp", ""),
            "cumulative_pnl": round(cumulative, 2),
            "pnl":            round(pnl, 2),
            "outcome":        t.get("outcome", "")
        })

    return curve


def generate_daily_pnl_summary(closed_trades):
    """
    Group closed trades by date and calculate daily stats.

    Returns:
        list of dicts: [{"date": "2026-08-10", "trades": 3, "wins": 2, "losses": 1, "pnl": 450.0}]
    """
    if not closed_trades:
        return []

    daily = {}
    for t in closed_trades:
        exit_ts = t.get("exit_timestamp", "")
        if not exit_ts:
            continue
        try:
            date = exit_ts[:10]  # "2026-08-10"
        except Exception:
            continue

        if date not in daily:
            daily[date] = {"date": date, "trades": 0, "wins": 0, "losses": 0, "pnl": 0.0}

        daily[date]["trades"] += 1
        pnl = t.get("realized_pnl_after_costs", 0) or 0
        daily[date]["pnl"] = round(daily[date]["pnl"] + pnl, 2)

        if t.get("outcome") == "WIN":
            daily[date]["wins"] += 1
        elif t.get("outcome") == "LOSS":
            daily[date]["losses"] += 1

    return sorted(daily.values(), key=lambda x: x["date"])


def paper_ready_for_live():
    """
    Check if paper trading period is sufficient to consider live trading.

    Criteria:
    1. At least PAPER_MIN_DAYS (30) days since first paper trade
    2. At least 20 closed trades
    3. Positive expectancy
    4. Win rate >= 40%
    5. Profit factor >= 1.2

    Returns:
        dict with readiness assessment
    """
    from paper_trading import load_portfolio, get_total_paper_days

    portfolio = load_portfolio()
    closed    = portfolio.get("closed_trades", [])
    metrics   = calculate_metrics(closed)
    days      = get_total_paper_days()

    criteria_met    = []
    criteria_failed = []

    # Check 1: Days
    min_days = config.PAPER_MIN_DAYS
    if days >= min_days:
        criteria_met.append(f"✅ {days} days of paper trading (min: {min_days})")
    else:
        criteria_failed.append(f"❌ Only {days} days (need {min_days})")

    # Check 2: Trade count
    if metrics["total_trades"] >= 20:
        criteria_met.append(f"✅ {metrics['total_trades']} trades completed (min: 20)")
    else:
        criteria_failed.append(f"❌ Only {metrics['total_trades']} trades (need 20)")

    # Check 3: Positive expectancy
    if metrics["expectancy"] > 0:
        criteria_met.append(f"✅ Positive expectancy: Rs {metrics['expectancy']}/trade")
    else:
        criteria_failed.append(f"❌ Negative expectancy: Rs {metrics['expectancy']}/trade")

    # Check 4: Win rate
    if metrics["win_rate"] >= 40:
        criteria_met.append(f"✅ Win rate: {metrics['win_rate']}% (min: 40%)")
    else:
        criteria_failed.append(f"❌ Win rate: {metrics['win_rate']}% (need 40%)")

    # Check 5: Profit factor
    pf = metrics["profit_factor"]
    if pf >= 1.2:
        criteria_met.append(f"✅ Profit factor: {pf} (min: 1.2)")
    else:
        criteria_failed.append(f"❌ Profit factor: {pf} (need 1.2)")

    ready = len(criteria_failed) == 0
    days_remaining = max(0, min_days - days)
    trades_needed  = max(0, 20 - metrics["total_trades"])

    if ready:
        recommendation = "🟢 All criteria met. You may consider transitioning to live trading with 1-lot strict sizing."
    elif days_remaining > 0:
        recommendation = f"Continue paper trading for {days_remaining} more days and complete {trades_needed} more trades."
    else:
        recommendation = "Paper trading period complete but performance criteria not met. Review strategy before going live."

    return {
        "ready":            ready,
        "days_elapsed":     days,
        "days_remaining":   days_remaining,
        "trades_completed": metrics["total_trades"],
        "trades_needed":    trades_needed,
        "criteria_met":     criteria_met,
        "criteria_failed":  criteria_failed,
        "recommendation":   recommendation,
        "metrics":          metrics
    }


def format_metrics_for_display(metrics):
    """Format metrics into display-ready strings."""
    if not metrics or metrics.get("total_trades", 0) == 0:
        return {"summary": "No trades yet"}

    pnl = metrics["total_pnl_after_costs"]
    pnl_str = f"+Rs {pnl:,.0f}" if pnl >= 0 else f"-Rs {abs(pnl):,.0f}"

    return {
        "total_trades":    str(metrics["total_trades"]),
        "win_rate":        f"{metrics['win_rate']}%",
        "profit_factor":   f"{metrics['profit_factor']:.2f}",
        "total_pnl":       pnl_str,
        "max_drawdown":    f"Rs {metrics['max_drawdown']:,.0f}",
        "expectancy":      f"Rs {metrics['expectancy']:,.0f}/trade",
        "avg_winner":      f"Rs {metrics['avg_winner']:,.0f}",
        "avg_loser":       f"Rs {metrics['avg_loser']:,.0f}",
        "best_trade":      f"Rs {metrics['best_trade']:,.0f}",
        "worst_trade":     f"Rs {metrics['worst_trade']:,.0f}",
        "avg_duration":    f"{metrics['avg_trade_duration_min']:.0f} min",
        "max_con_wins":    str(metrics["max_consecutive_wins"]),
        "max_con_losses":  str(metrics["max_consecutive_losses"])
    }
