"""Telegram notification module for the trading bot.

Sends alerts for:
- Trade entries
- Trade wins/losses
- Hourly performance summaries
- Risk management events (halts, loss limits)
- Startup confirmations
"""

import os
import sys
import time
import json
import threading
import urllib.request


class TelegramNotifier:
    """Sends formatted alerts to Telegram via Bot API."""

    def __init__(self, bot_token: str = None, chat_id: str = None):
        self.bot_token = bot_token or os.getenv("TELEGRAM_BOT_TOKEN", "")
        self.chat_id = chat_id or os.getenv("TELEGRAM_CHAT_ID", "")
        self.enabled = bool(self.bot_token and self.chat_id)
        if not self.enabled:
            print("[telegram] No token/chat_id configured — notifications disabled")

    def send(self, message: str, silent: bool = False):
        """Send a Telegram message in a background thread."""
        if not self.enabled:
            return
        threading.Thread(
            target=self._send_sync, args=(message, silent), daemon=True
        ).start()

    def _send_sync(self, message: str, silent: bool):
        """Write to Telegram queue — daemon sends via proxychains."""
        try:
            queue_file = "/tmp/telegram_queue_poly.jsonl"
            with open(queue_file, "a") as f:
                f.write(message + "\n---MSG_END---\n")
        except Exception as e:
            print(f"[telegram] Queue error: {e}")

    # ── Alert templates ──────────────────────────────────────────

    def startup_alert(self, config: dict):
        """Send startup notification with current configuration."""
        mode = "PAPER" if config.get("dry_run", True) else "🔴 LIVE"
        self.send(
            f"🚀 *PolyBot Started*\n\n"
            f"Mode: *{mode}*\n"
            f"Kelly: {config.get('kelly_fraction', 0.25)*100:.0f}% | "
            f"Bets: ${config.get('min_bet', 5):.0f}–${config.get('max_bet', 25):.0f}\n"
            f"Entry: T-{config.get('entry_start', 240)}s to T-{config.get('entry_end', 10)}s\n"
            f"Min Prob: {config.get('min_prob', 0.80)*100:.0f}% | "
            f"Min Edge: {config.get('min_edge', 0.05)*100:.0f}%"
        )

    def trade_alert(
        self,
        side: str,
        price: float,
        amount: float,
        market_slug: str,
        dry_run: bool,
        edge: float = 0,
        kelly_size: float = 0,
        window_time: str = "",
        btc_delta: float = 0,
    ):
        """Notify about a new trade entry."""
        mode = "📝 PAPER" if dry_run else "🔔 LIVE"
        header = f"{mode} *TRADE* {window_time}\n"
        if window_time:
            header = f"{mode} *TRADE* {window_time}\n"
        delta_str = f"\nBTC Delta: {btc_delta:+.3f}%" if btc_delta else ""
        self.send(
            f"{header}"
            f"Side: *{side}*\n"
            f"Price: ${price:.4f}\n"
            f"Amount: ${amount:.2f} (Kelly: ${kelly_size:.2f})\n"
            f"Edge: {edge*100:.1f}%{delta_str}\n"
            f"Market: `{market_slug}`"
        )

    def win_alert(self, profit: float, total_pnl: float, btc_delta: float = 0):
        """Notify about a winning trade."""
        msg = f"✅ *WIN* +${profit:.2f}\nTotal P&L: ${total_pnl:+.2f}"
        if btc_delta:
            msg += f"\nBTC Δ: {btc_delta:+.3f}%"
        self.send(msg)

    def loss_alert(self, loss: float, total_pnl: float, consecutive: int = 0, btc_delta: float = 0):
        """Notify about a losing trade."""
        lines = [f"❌ *LOSS* -${abs(loss):.2f}", f"Total P&L: ${total_pnl:+.2f}"]
        if btc_delta:
            lines.append(f"BTC Δ: {btc_delta:+.3f}%")
        if consecutive > 0:
            lines.append(f"Consecutive losses: {consecutive}")
        self.send("\n".join(lines))

    def hourly_summary(self, hourly: dict, overall: dict):
        """Send hourly performance report."""
        h = hourly
        o = overall

        lines = [
            "📊 *HOURLY SUMMARY*",
            "",
            "*This hour:*",
            f"  Trades: {h['trades']} ({h['wins']}W / {h['losses']}L)",
            f"  Win rate: {h['win_rate']:.1f}%",
            f"  P&L: ${h['pnl']:+.2f}",
        ]

        if h["trades"] > 0:
            lines.append(f"  Avg edge at entry: {h['avg_edge']*100:.1f}%")
            lines.append(f"  Avg BTC delta: {h['avg_delta']:.3f}%")
            lines.append(f"  Best trade: ${h['best_trade']:+.2f}")
            lines.append(f"  Worst trade: ${h['worst_trade']:+.2f}")

        lines.append(f"  Windows seen: {h['windows_seen']}")
        lines.append(f"  Windows skipped: {h['windows_skipped']} (no signal)")

        lines.extend([
            "",
            "*Overall:*",
            f"  Total trades: {o['total_trades']} ({o['wins']}W / {o['losses']}L)",
            f"  Win rate: {o['win_rate']:.1f}%",
            f"  Total P&L: ${o['pnl']:+.2f}",
            f"  Bankroll: ${o['bankroll']:.2f}",
        ])

        self.send("\n".join(lines))

    def risk_alert(self, reason: str):
        """Alert about a risk management event."""
        self.send(f"⚠️ *RISK HALT*\n{reason}")

    def error_alert(self, error: str):
        """Notify about an error."""
        self.send(f"🚨 *ERROR*\n```\n{error[:500]}\n```")

    def status_update(self, stats: dict):
        """Send a general status update."""
        self.send(
            f"📊 *Status*\n"
            f"Trades: {stats.get('total_trades', 0)}\n"
            f"W/L: {stats.get('wins', 0)}/{stats.get('losses', 0)}\n"
            f"Win rate: {stats.get('win_rate', 0):.1f}%\n"
            f"P&L: ${stats.get('pnl', 0):.2f}\n"
            f"Bankroll: ${stats.get('bankroll', 0):.2f}"
        )

    def daily_summary(self, overall: dict, daily: dict = None):
        """Send daily performance summary."""
        d = daily or {}
        lines = [
            "📅 *DAILY SUMMARY*",
            "",
            "*Today:*",
            f"  Trades: {d.get('trades', 0)} ({d.get('wins', 0)}W / {d.get('losses', 0)}L)",
            f"  Win rate: {d.get('win_rate', 0):.1f}%",
            f"  P&L: ${d.get('pnl', 0):+.2f}",
            "",
            "*All Time:*",
            f"  Total trades: {overall['total_trades']} ({overall['wins']}W / {overall['losses']}L)",
            f"  Win rate: {overall['win_rate']:.1f}%",
            f"  Total P&L: ${overall['pnl']:+.2f}",
            f"  Bankroll: ${overall['bankroll']:.2f}",
        ]
        self.send("\n".join(lines))
