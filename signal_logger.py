"""
signal_logger.py  (v4)
Enhanced trade journal with paper trading integration.
Logs every signal (TRADE/WAIT/NO_TRADE) and auto-updates exit results.
"""

import csv
import os
import time
from datetime import datetime

LOG_FILE = "data/signals.csv"

FIELDS = [
    "timestamp", "trade_id", "nifty_spot", "decision", "action", "bias",
    "strike", "expiry", "entry_low", "entry_high", "stop_loss", "target",
    "lots", "confidence", "reasoning", "spot_trigger",
    # Paper trade exit fields:
    "exit_timestamp", "exit_price", "exit_reason",
    "realized_pnl", "realized_pnl_after_costs", "trade_duration_min",
    "outcome", "notes"
]


def ensure_log_file():
    """Creates the data folder and CSV file with headers if they don't exist."""
    os.makedirs("data", exist_ok=True)

    if not os.path.exists(LOG_FILE):
        for attempt in range(5):
            try:
                with open(LOG_FILE, "w", newline="", encoding="utf-8") as f:
                    writer = csv.DictWriter(f, fieldnames=FIELDS)
                    writer.writeheader()
                break
            except (PermissionError, IOError):
                time.sleep(0.1)


def log_signal(signal, nifty_spot, trade_id=None):
    """
    Log a new signal to the CSV journal.

    Handles both v3 and v4 signal formats:
    - v4: signal has 'decision' (TRADE/WAIT/NO_TRADE) and 'action' (BUY_CE/BUY_PE)
    - v3: signal has 'recommended_action' (Buy CE/Buy PE/No Trade)
    """
    ensure_log_file()

    # Determine decision and action from signal format
    decision = signal.get("decision", "")
    action   = signal.get("action", "")

    # v3 fallback
    if not decision:
        rec = signal.get("recommended_action", "")
        if rec in ["Buy CE", "Buy PE"]:
            decision = "TRADE"
            action   = "BUY_CE" if "CE" in rec else "BUY_PE"
        elif "No Trade" in rec:
            decision = "NO_TRADE"
        else:
            decision = rec

    row = {
        "timestamp":    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "trade_id":     trade_id or "",
        "nifty_spot":   nifty_spot,
        "decision":     decision,
        "action":       action,
        "bias":         signal.get("bias", ""),
        "strike":       signal.get("strike", ""),
        "expiry":       signal.get("expiry", ""),
        "entry_low":    signal.get("entry_range_low", ""),
        "entry_high":   signal.get("entry_range_high", ""),
        "stop_loss":    signal.get("stop_loss", ""),
        "target":       signal.get("target", ""),
        "lots":         signal.get("lots_suggested", ""),
        "confidence":   signal.get("confidence", ""),
        "reasoning":    signal.get("reasoning", ""),
        "spot_trigger": signal.get("spot_trigger", ""),
        # Exit fields — empty at signal time
        "exit_timestamp": "",
        "exit_price":     "",
        "exit_reason":    "",
        "realized_pnl":   "",
        "realized_pnl_after_costs": "",
        "trade_duration_min": "",
        "outcome":        "",
        "notes":          ""
    }

    for attempt in range(5):
        try:
            with open(LOG_FILE, "a", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=FIELDS)
                writer.writerow(row)
            return True
        except (PermissionError, IOError) as e:
            if attempt < 4:
                time.sleep(0.2)
            else:
                print(f"Failed to log signal after 5 attempts: {e}")
                return False


def update_trade_outcome(trade_id, exit_data):
    """
    Update an existing signal row with trade exit results.
    Finds the row by trade_id and fills in exit fields.

    Args:
        trade_id: The paper trade ID (e.g., "PT-20260810-001")
        exit_data: dict with keys: exit_timestamp, exit_price, exit_reason,
                   realized_pnl, realized_pnl_after_costs, trade_duration_min, outcome
    """
    ensure_log_file()

    rows    = []
    updated = False

    for attempt in range(5):
        try:
            with open(LOG_FILE, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    if row.get("trade_id") == trade_id and not row.get("outcome"):
                        row["exit_timestamp"]          = exit_data.get("exit_timestamp", "")
                        row["exit_price"]              = exit_data.get("exit_price", "")
                        row["exit_reason"]             = exit_data.get("exit_reason", "")
                        row["realized_pnl"]            = exit_data.get("realized_pnl", "")
                        row["realized_pnl_after_costs"] = exit_data.get("realized_pnl_after_costs", "")
                        row["trade_duration_min"]      = exit_data.get("trade_duration_min", "")
                        row["outcome"]                 = exit_data.get("outcome", "")
                        updated = True
                    rows.append(row)
            break
        except (PermissionError, IOError):
            time.sleep(0.1)

    if updated:
        for attempt in range(5):
            try:
                with open(LOG_FILE, "w", newline="", encoding="utf-8") as f:
                    writer = csv.DictWriter(f, fieldnames=FIELDS)
                    writer.writeheader()
                    for row in rows:
                        # Ensure all fields exist for backward compat
                        safe_row = {k: row.get(k, "") for k in FIELDS}
                        writer.writerow(safe_row)
                return True
            except (PermissionError, IOError):
                time.sleep(0.2)

    return updated


def get_signal_history(limit=20):
    """Returns the last N signals from the log, most recent first."""
    ensure_log_file()
    rows = []

    for attempt in range(5):
        try:
            with open(LOG_FILE, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                rows = list(reader)
            break
        except (PermissionError, IOError):
            time.sleep(0.1)

    return rows[-limit:][::-1]


def get_trade_journal(limit=50):
    """
    Returns last N completed trades (those with outcome filled in).
    Used by the performance dashboard.
    """
    ensure_log_file()
    rows = []

    for attempt in range(5):
        try:
            with open(LOG_FILE, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                rows = [r for r in reader if r.get("outcome")]
            break
        except (PermissionError, IOError):
            time.sleep(0.1)

    return rows[-limit:][::-1]


def calculate_accuracy():
    """
    Calculate win rate from logged signals where outcome is filled.
    Handles both v3 (Right/Wrong) and v4 (WIN/LOSS) formats.
    """
    rows   = get_signal_history(limit=1000)
    scored = [
        r for r in rows
        if r.get("outcome") in ("Right", "Wrong", "WIN", "LOSS")
    ]

    if not scored:
        return None

    right = len([
        r for r in scored
        if r.get("outcome") in ("Right", "WIN")
    ])
    total    = len(scored)
    accuracy = round((right / total) * 100, 1)

    return {
        "total_scored":  total,
        "right":         right,
        "wrong":         total - right,
        "accuracy_pct":  accuracy
    }


if __name__ == "__main__":
    ensure_log_file()
    print(f"Log file ready at: {LOG_FILE}")
    accuracy = calculate_accuracy()
    if accuracy:
        print(f"Accuracy: {accuracy['accuracy_pct']}% ({accuracy['right']}/{accuracy['total_scored']})")
    else:
        print("No scored signals yet.")