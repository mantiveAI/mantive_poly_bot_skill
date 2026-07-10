"""Performance tracker and analytics logger for the trading bot.

Three log files, all append-only CSV:

1. signals.csv — Every signal evaluated (traded or not).
2. trades.csv — Full lifecycle of every trade.
3. sessions.csv — Session summaries.

Also provides console logging for key events.
"""

import os
import csv
import time
from dataclasses import dataclass, field
from typing import Optional


# ── Signal record ───────────────────────────────────────────────────

SIGNAL_FIELDS = [
    "timestamp", "window_ts", "window_time",
    "btc_price", "opening_price", "btc_delta_pct",
    "up_price", "down_price", "seconds_remaining",
    "side", "true_prob", "market_price", "edge", "kelly_size",
    "action", "skip_reason",
    "actual_price", "actual_edge", "fill_price", "slippage",
]

# ── Trade record ────────────────────────────────────────────────────

TRADE_FIELDS = [
    "timestamp", "window_ts", "window_time", "trade_id",
    "side", "entry_price", "entry_shares", "entry_cost",
    "edge_at_entry", "prob_at_entry", "btc_delta_at_entry",
    "seconds_remaining_at_entry", "entry_latency_ms",
    "max_prob_during_hold", "min_prob_during_hold",
    "max_sell_price_seen", "min_sell_price_seen",
    "exit_type", "exit_price", "exit_shares_sold", "exit_revenue",
    "residual_shares", "residual_value", "exit_latency_ms",
    "btc_final_price", "btc_final_delta_pct",
    "won_resolution", "resolution_payout", "resolution_method",
    "claim_result",
    "profit", "return_pct", "profit_if_held",
]

# ── Session record ──────────────────────────────────────────────────

SESSION_FIELDS = [
    "start_time", "end_time",
    "start_balance", "end_balance",
    "real_pnl", "tracked_pnl", "pnl_drift",
    "trades", "wins", "losses", "win_rate",
    "avg_entry_price", "avg_edge", "avg_delta",
]


class Tracker:
    """Logs trading activity to CSV files and console."""

    def __init__(self, log_dir: str = "logs", log_executions: bool = False):
        self.log_dir = log_dir
        self.log_executions = log_executions
        os.makedirs(log_dir, exist_ok=True)

        self._signal_path = os.path.join(log_dir, "signals.csv")
        self._trade_path = os.path.join(log_dir, "trades.csv")
        self._session_path = os.path.join(log_dir, "sessions.csv")

        self._ensure_headers(self._signal_path, SIGNAL_FIELDS)
        self._ensure_headers(self._trade_path, TRADE_FIELDS)
        self._ensure_headers(self._session_path, SESSION_FIELDS)

        self._session_start_balance: float = 0.0
        self._current_trade: dict = {}
        self._trade_count: int = 0

        # Hold-period tracking
        self._max_prob_hold: float = 0.0
        self._min_prob_hold: float = 1.0
        self._max_sell_price: float = 0.0
        self._min_sell_price: float = 1.0

    def _ensure_headers(self, path: str, fields: list):
        """Write CSV headers if the file is empty."""
        if os.path.exists(path) and os.path.getsize(path) > 0:
            return
        with open(path, "a", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()

    def set_session_balance(self, balance: float):
        """Record starting balance for the session."""
        self._session_start_balance = balance

    # ── Logging methods ──────────────────────────────────────────

    def log(
        self,
        level: str,
        message: str,
        extra: dict = None,
    ):
        """Log an event to console with structured formatting."""
        timestamp = time.strftime("%H:%M:%S")
        prefix = {
            "info": "📋",
            "trade": "💹",
            "signal": "📡",
            "error": "❌",
            "warn": "⚠️",
            "profit": "💰",
            "loss": "📉",
        }.get(level, "•")

        print(f"  {prefix} [{timestamp}] {message}")

        if extra:
            for k, v in extra.items():
                print(f"      {k}: {v}")

    def log_signal(
        self,
        window_ts: int,
        btc_price: float,
        opening_price: float,
        up_price: float,
        down_price: float,
        seconds_remaining: float,
        side: str = "",
        true_prob: float = 0.0,
        market_price: float = 0.0,
        edge: float = 0.0,
        kelly_size: float = 0.0,
        action: str = "no_signal",
        skip_reason: str = "",
        actual_price: float = 0.0,
        actual_edge: float = 0.0,
        fill_price: float = 0.0,
        slippage: float = 0.0,
    ):
        """Log a signal evaluation to signals.csv."""
        btc_delta_pct = (
            ((btc_price - opening_price) / opening_price * 100)
            if opening_price > 0
            else 0.0
        )

        row = {
            "timestamp": time.time(),
            "window_ts": window_ts,
            "window_time": time.strftime("%H:%M:%S", time.localtime(window_ts)),
            "btc_price": btc_price,
            "opening_price": opening_price,
            "btc_delta_pct": btc_delta_pct,
            "up_price": up_price,
            "down_price": down_price,
            "seconds_remaining": seconds_remaining,
            "side": side,
            "true_prob": true_prob,
            "market_price": market_price,
            "edge": edge,
            "kelly_size": kelly_size,
            "action": action,
            "skip_reason": skip_reason,
            "actual_price": actual_price,
            "actual_edge": actual_edge,
            "fill_price": fill_price,
            "slippage": slippage,
        }

        with open(self._signal_path, "a", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=SIGNAL_FIELDS)
            writer.writerow(row)

    def log_trade_entry(
        self,
        window_ts: int,
        side: str,
        entry_price: float,
        entry_shares: float,
        entry_cost: float,
        edge: float,
        prob: float,
        btc_delta: float,
        seconds_remaining: float,
        latency_ms: float = 0.0,
    ):
        """Record a trade entry."""
        self._trade_count += 1
        trade_id = f"trade_{self._trade_count}_{int(time.time())}"

        self._current_trade = {
            "timestamp": time.time(),
            "window_ts": window_ts,
            "window_time": time.strftime("%H:%M:%S", time.localtime(window_ts)),
            "trade_id": trade_id,
            "side": side,
            "entry_price": entry_price,
            "entry_shares": entry_shares,
            "entry_cost": entry_cost,
            "edge_at_entry": edge,
            "prob_at_entry": prob,
            "btc_delta_at_entry": btc_delta,
            "seconds_remaining_at_entry": seconds_remaining,
            "entry_latency_ms": latency_ms,
        }

        # Reset hold-period tracking
        self._max_prob_hold = prob
        self._min_prob_hold = prob
        self._max_sell_price = entry_price
        self._min_sell_price = entry_price

        self.log("trade", f"ENTRY — {side} {entry_shares:.0f}sh @ ${entry_price:.3f} = ${entry_cost:.2f} "
                 f"(edge={edge:.1%}, prob={prob:.1%})")

    def update_hold_stats(self, current_prob: float, current_sell_price: float):
        """Update hold-period min/max stats."""
        self._max_prob_hold = max(self._max_prob_hold, current_prob)
        self._min_prob_hold = min(self._min_prob_hold, current_prob)
        self._max_sell_price = max(self._max_sell_price, current_sell_price)
        self._min_sell_price = min(self._min_sell_price, current_sell_price)

    def log_trade_resolve(
        self,
        btc_final_price: float,
        opening_price: float,
        won: bool,
        profit: float,
        exit_revenue: float = 0.0,
        resolution_method: str = "balance_check",
        claim_result: str = "not_attempted",
    ):
        """Log trade resolution to trades.csv."""
        if not self._current_trade:
            return

        entry = self._current_trade
        btc_final_delta = (
            ((btc_final_price - opening_price) / opening_price * 100)
            if opening_price > 0
            else 0.0
        )
        return_pct = (
            (profit / entry["entry_cost"] * 100) if entry["entry_cost"] > 0 else 0.0
        )

        row = {
            **entry,
            "max_prob_during_hold": self._max_prob_hold,
            "min_prob_during_hold": self._min_prob_hold,
            "max_sell_price_seen": self._max_sell_price,
            "min_sell_price_seen": self._min_sell_price,
            "exit_type": "resolution",
            "exit_price": 1.0 if won else 0.0,
            "exit_shares_sold": entry["entry_shares"],
            "exit_revenue": exit_revenue,
            "residual_shares": 0,
            "residual_value": 0,
            "exit_latency_ms": 0,
            "btc_final_price": btc_final_price,
            "btc_final_delta_pct": btc_final_delta,
            "won_resolution": won,
            "resolution_payout": entry["entry_shares"] if won else 0.0,
            "resolution_method": resolution_method,
            "claim_result": claim_result,
            "profit": profit,
            "return_pct": return_pct,
            "profit_if_held": entry["entry_shares"] - entry["entry_cost"] if won else -entry["entry_cost"],
        }

        with open(self._trade_path, "a", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=TRADE_FIELDS)
            writer.writerow(row)

        self._current_trade = {}

        emoji = "✅" if won else "❌"
        self.log(
            "profit" if won else "loss",
            f"RESOLVE — {emoji} {entry['side']}: ${profit:+.2f} "
            f"({return_pct:+.1f}%) | method={resolution_method}",
        )

    def session_summary(self, stats: dict):
        """Write end-of-session summary."""
        end_time = time.time()

        row = {
            "start_time": stats.get("start_time", 0),
            "end_time": end_time,
            "start_balance": self._session_start_balance,
            "end_balance": stats.get("bankroll", 0),
            "real_pnl": 0.0,
            "tracked_pnl": stats.get("pnl", 0),
            "pnl_drift": 0.0,
            "trades": stats.get("total_trades", 0),
            "wins": stats.get("wins", 0),
            "losses": stats.get("losses", 0),
            "win_rate": stats.get("win_rate", 0),
            "avg_entry_price": 0.0,
            "avg_edge": 0.0,
            "avg_delta": 0.0,
        }

        with open(self._session_path, "a", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=SESSION_FIELDS)
            writer.writerow(row)

        duration = end_time - stats.get("start_time", end_time)
        hours = int(duration // 3600)
        minutes = int((duration % 3600) // 60)

        print(f"\n{'=' * 55}")
        print(f"  SESSION SUMMARY")
        print(f"  Duration: {hours}h {minutes}m")
        print(f"  Trades: {stats.get('total_trades', 0)} "
              f"({stats.get('wins', 0)}W / {stats.get('losses', 0)}L)")
        print(f"  Win Rate: {stats.get('win_rate', 0):.1f}%")
        print(f"  P&L: ${stats.get('pnl', 0):+.2f}")
        print(f"  Bankroll: ${stats.get('bankroll', 0):.2f}")
        print(f"  Consecutive Losses: {stats.get('consecutive_losses', 0)}")
        print(f"{'=' * 55}")
