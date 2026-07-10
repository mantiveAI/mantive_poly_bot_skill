#!/usr/bin/env python3
"""
PolyBot — Polymarket BTC 5-Minute Oracle Lag Scalper

An algorithmic trading bot that exploits the oracle lag between
Binance real-time BTC prices and Polymarket's 5-minute binary markets.

Quick start:
  python bot.py --mode paper          # Paper trading (safe, default)
  python bot.py --mode live           # Live trading (requires confirmation)
  python bot.py --test-clob           # Test CLOB connection
  python bot.py --test-binance        # Test Binance price feed

Architecture:
  bot.py              – Main loop, window management, lifecycle
  strategy.py         – Brownian motion probability + Kelly sizing
  market.py           – Polymarket market discovery via Gamma API
  price_feed.py       – Binance WebSocket real-time BTC price
  executor.py         – Polymarket CLOB order execution
  risk.py             – Risk management (loss limits, halt rules)
  tracker.py          – CSV logging and analytics
  telegram_notifier.py – Telegram alerts
"""

import os
import sys
import time
import signal
import math
import statistics
import argparse
import subprocess
import datetime as dt
from dotenv import load_dotenv

from market import (
    get_current_market, current_window_ts, market_slug, PERIOD_SECONDS,
    test_market_discovery,
)
from price_feed import BinancePriceFeed
from strategy import (
    evaluate, estimate_true_probability, get_skip_reason,
    StrategyConfig, TradingStats,
)
from executor import Executor, FILLED, PARTIAL, MATCHED, FAILED
from risk import RiskManager, RiskConfig
from tracker import Tracker
from telegram_notifier import TelegramNotifier


# ── Constants ───────────────────────────────────────────────────────

POSITION_CHECK_INTERVAL = 3
PRICE_REFRESH_SECONDS = 5.0
STATUS_PRINT_INTERVAL = 30
EARLY_EXIT_PROFIT_PCT = 0.05     # Exit early when unrealized return > 5%
EARLY_EXIT_SECURE_SECONDS = 60   # Exit when < 60s left and in profit
EARLY_EXIT_MIN_PROB = 0.50       # Only exit early if our win prob is still > 50%
STOP_LOSS_PCT = 0.50             # Cut loss when position drops 50%+ to salvage capital


class PolyBot:
    """Main trading bot orchestrator."""

    def __init__(self, mode: str = "paper"):
        load_dotenv()

        # Override .env TRADE_MODE with CLI --mode
        self.dry_run = mode == "paper"
        self.period = int(os.getenv("MARKET_PERIOD", "5"))

        # Strategy config
        self.strategy_config = StrategyConfig(
            min_edge=float(os.getenv("MIN_EDGE", "0.03")),
            min_prob=float(os.getenv("MIN_PROB", "0.60")),
            safety_factor=float(os.getenv("SAFETY_FACTOR", "0.85")),
            entry_window_start=int(os.getenv("ENTRY_WINDOW_START", "240")),
            entry_window_end=int(os.getenv("ENTRY_WINDOW_END", "10")),
            kelly_fraction=float(os.getenv("KELLY_FRACTION", "0.25")),
            min_bet=float(os.getenv("MIN_BET", "1.0")),
            max_bet=float(os.getenv("MAX_BET", "2.0")),
            min_btc_delta=float(os.getenv("MIN_BTC_DELTA", "0.003")),
            min_price=float(os.getenv("MIN_PRICE", "0.05")),
            max_price=float(os.getenv("MAX_PRICE", "0.99")),
        )

        initial_bankroll = float(os.getenv("BANKROLL", "100.0"))

        # Risk management
        self.risk = RiskManager(RiskConfig(
            max_trade_size=float(os.getenv("MAX_TRADE_SIZE", "25.0")),
            max_daily_loss=float(os.getenv("MAX_DAILY_LOSS", "30.0")),
            max_open_positions=int(os.getenv("MAX_OPEN_POSITIONS", "1")),
            max_consecutive_losses=int(os.getenv("MAX_CONSECUTIVE_LOSSES", "5")),
            max_position_size=float(os.getenv("MAX_POSITION_SIZE", "25.0")),
            daily_loss_limit=float(os.getenv("DAILY_LOSS_LIMIT", "30.0")),
        ))

        # Core modules
        self.price_feed = BinancePriceFeed()
        self.executor = Executor(
            private_key=os.getenv("POLY_PRIVATE_KEY", ""),
            funder_address=os.getenv("FUNDER_ADDRESS", ""),
            dry_run=self.dry_run,
        )
        self.telegram = TelegramNotifier()
        self.tracker = Tracker(
            log_dir=os.getenv("LOG_DIR", "logs"),
            log_executions=os.getenv("LOG_EXECUTIONS", "false").lower() == "true",
        )

        # Start Telegram daemon (ensures notifications send via proxychains)
        subprocess.Popen(
            ["proxychains4", "-q", sys.executable, "telegram_daemon.py"],
            cwd=os.path.dirname(os.path.abspath(__file__)),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        print("[bot] Telegram daemon started")

        # Trading stats (strategy level)
        self.stats = TradingStats(bankroll=initial_bankroll)
        self.stats.hourly.hour_start = time.time()

        # Dynamic vol tracking
        self._vol_fallback = 0.12
        self._rolling_vol_windows = int(os.getenv("ROLLING_VOL_WINDOWS", "12"))
        self._vol_floor = float(os.getenv("VOL_FLOOR", "0.06"))
        self._vol_cap = float(os.getenv("VOL_CAP", "0.30"))
        self._recent_window_deltas: list = []

        # Runtime state
        self._running = False
        self._current_window: int = 0
        self._opening_price: float = 0.0
        self._last_hour_check: int = 0
        self.risk.state.open_positions = 0  # Reset at startup

        # Trade state
        self._traded: bool = False
        self._trade_attempted: bool = False
        self._trade_side: str = ""
        self._trade_price: float = 0.0
        self._trade_cost: float = 0.0
        self._trade_shares: float = 0.0
        self._trade_token_id: str = ""
        self._trade_signal: object = None  # TradeSignal

        # Unknown submission state — bridge result uncertain, may have filled
        self._unknown_submission: dict = {}  # {side, price, amount, token_id, slug, signal}

        # Track hold-period stats
        self._last_position_check: float = 0.0
        self._last_status_print: float = 0.0
        self._last_tick_context: dict = {}
        self._last_sell_price_seen: float = 0.0

        # Balance-verified trading
        self._session_start_balance: float = 0.0
        self._session_start_time: float = time.time()
        self._balance_before_buy: float = 0.0

        # Daily summary tracking
        self._daily_trades: int = 0
        self._daily_wins: int = 0
        self._daily_losses: int = 0
        self._daily_pnl: float = 0.0
        self._last_daily_check: int = int(time.time() // 86400)

        # CLOB circuit breaker
        self._consecutive_buy_failures: int = 0
        self._clob_halted: bool = False
        self._HALT_AFTER_FAILURES: int = 999

        # Price caching
        self._cached_up: float = 0.50
        self._cached_down: float = 0.50
        self._price_last_fetched: float = 0.0

    # ── Main lifecycle ────────────────────────────────────────────

    def start(self):
        """Start the bot main loop."""
        kf = self.strategy_config.kelly_fraction
        mp = self.strategy_config.min_prob
        me = self.strategy_config.min_edge

        print("=" * 55)
        print(f"  PolyBot — BTC 5-Min Oracle Lag Scalper")
        print(f"  Mode: {'PAPER TRADING' if self.dry_run else '🔴 LIVE TRADING'}")
        print(f"  Kelly: {kf*100:.0f}% | "
              f"Bets: ${self.strategy_config.min_bet:.0f}–${self.strategy_config.max_bet:.0f}")
        print(f"  Min prob: {mp:.0%} | Min edge: {me:.0%} | "
              f"Safety factor: {self.strategy_config.safety_factor:.2f}")
        print(f"  Entry: T-{self.strategy_config.entry_window_start}s to "
              f"T-{self.strategy_config.entry_window_end}s")
        print(f"  Daily loss limit: ${self.risk.config.daily_loss_limit:.0f}")
        print(f"  Max consecutive losses: {self.risk.config.max_consecutive_losses}")
        print(f"  Bankroll: ${self.stats.bankroll:.2f}")
        print("=" * 55)

        # Initialize executor for live mode
        if not self.dry_run:
            if not self.executor.initialize():
                print("\n❌ Failed to initialize executor. Check credentials in .env")
                return
            balance = self.executor.get_balance()
            print(f"  USDC balance: ${balance:.2f}")
            self.stats.bankroll = balance
            self._session_start_balance = balance
            self.risk.initialize(balance)
            self.tracker.set_session_balance(balance)
        else:
            print("  [paper trading — no wallet required]")
            self._session_start_balance = self.stats.bankroll
            self.risk.initialize(self.stats.bankroll)
            self.tracker.set_session_balance(self.stats.bankroll)

        # Start price feed
        self.price_feed.start()
        print("\n⏳ Waiting for BTC price from Binance...")
        price = self.price_feed.wait_for_price(timeout=30)
        if not price:
            print("❌ No price feed. Check internet connection.")
            return
        print(f"✅ BTC: ${price:,.2f} (source: {self.price_feed.state.source})")

        # Telegram startup alert
        self.telegram.startup_alert({
            "dry_run": self.dry_run,
            "kelly_fraction": kf,
            "min_edge": self.strategy_config.min_edge,
            "min_prob": self.strategy_config.min_prob,
            "min_bet": self.strategy_config.min_bet,
            "max_bet": self.strategy_config.max_bet,
            "entry_start": self.strategy_config.entry_window_start,
            "entry_end": self.strategy_config.entry_window_end,
        })

        # Immediate balance check at startup — report untracked trades
        if not self.dry_run and self.executor._initialized:
            try:
                start_bal = self.executor.get_balance()
                drift = abs(start_bal - self.stats.bankroll)
                if drift > 0.50:
                    orig_bal = self.stats.bankroll
                    self.stats.bankroll = start_bal
                    if start_bal > 0:
                        self.telegram.send(
                            f"💰 *Balance Sync*\n"
                            f"${orig_bal:.2f} → ${start_bal:.2f} (${start_bal - orig_bal:+.2f})"
                        )
            except:
                pass

        # Register signal handlers
        self._running = True
        self._last_hour_check = int(time.time() // 3600)
        signal.signal(signal.SIGINT, self._handle_shutdown)
        signal.signal(signal.SIGTERM, self._handle_shutdown)

        print("\n🚀 Running. Press Ctrl+C to stop.\n")
        self._main_loop()

    def _handle_shutdown(self, signum, frame):
        """Graceful shutdown handler."""
        print("\n\n⏹️  Shutting down...")
        self._running = False

    def _main_loop(self):
        """Main event loop — process each tick."""
        while self._running:
            try:
                self._tick()
                self._check_hourly_summary()
            except Exception as e:
                print(f"[error] {e}")
                self.telegram.error_alert(str(e))
                self.tracker.log("error", str(e))
            time.sleep(0.25)

    # ── Tick logic ─────────────────────────────────────────────────

    def _tick(self):
        """Process one tick of the main loop."""
        now = time.time()
        period_secs = PERIOD_SECONDS[self.period]
        window_ts = int(now) - (int(now) % period_secs)

        btc_price, is_fresh = self.price_feed.get_price()
        if not is_fresh or btc_price <= 0:
            return

        # New window detection
        if window_ts != self._current_window:
            self._on_new_window(window_ts, closing_btc_price=btc_price)

        seconds_remaining = (window_ts + period_secs) - now

        # Capture opening price
        if self._opening_price <= 0:
            self._opening_price = btc_price
            print(f"  📌 Window open: BTC ${btc_price:,.2f}")

        # If we already traded, monitor the position
        if self._traded:
            self._monitor_position(btc_price, seconds_remaining, now)
            return

        # Already attempted a trade this window
        if self._trade_attempted:
            return

        # Look for entry signal
        up_price, down_price = self._get_market_prices(btc_price, seconds_remaining)

        realized_vol = self._compute_realized_vol()
        signal_result = evaluate(
            btc_price=btc_price,
            opening_price=self._opening_price,
            up_market_price=up_price,
            down_market_price=down_price,
            seconds_remaining=seconds_remaining,
            bankroll=self.stats.bankroll,
            config=self.strategy_config,
            realized_vol=realized_vol,
        )

        # Store context for window-end logging
        self._last_tick_context = {
            "btc_price": btc_price,
            "up_price": up_price,
            "down_price": down_price,
            "seconds_remaining": seconds_remaining,
            "window_ts": self._current_window,
            "signal": signal_result,
        }

        if signal_result:
            self._execute_trade(signal_result, seconds_remaining)

        # Periodic status line
        if now - self._last_status_print >= STATUS_PRINT_INTERVAL:
            self._last_status_print = now
            self._print_status(btc_price, seconds_remaining)

    # ── Trade execution ────────────────────────────────────────────

    def _execute_trade(self, signal, seconds_remaining: float):
        """Execute a trade based on a strategy signal."""

        # Determine which token to buy
        if not self.dry_run and self.executor._initialized:
            market = get_current_market(self.period)
            if not market:
                self.tracker.log("error", "Cannot find market for trade")
                return
            token_id = market.token_id_up if signal.side == "UP" else market.token_id_down
            slug = market.slug
        else:
            token_id = f"paper_{signal.side.lower()}"
            slug = market_slug(self.period)

        # Risk check (after market fetch to get token_id/slug)
        allowed, reason = self.risk.can_trade(
            signal.kelly_size,
            token_id=token_id,
            side=signal.side,
            window_slug=slug,
        )
        if not allowed:
            self.tracker.log("warn", f"Trade blocked by risk: {reason}")
            self.tracker.log_signal(
                window_ts=self._current_window,
                btc_price=0,
                opening_price=self._opening_price,
                up_price=0,
                down_price=0,
                seconds_remaining=seconds_remaining,
                side=signal.side,
                true_prob=signal.true_prob,
                market_price=signal.market_price,
                edge=signal.edge,
                kelly_size=signal.kelly_size,
                action="blocked_risk",
                skip_reason=reason,
            )
            return  # NOT setting _trade_attempted — can scan for next signal

        self.tracker.log(
            "signal",
            f"SIGNAL — {signal.side} | prob={signal.true_prob:.1%} | "
            f"price=${signal.market_price:.3f} | edge={signal.edge:.1%} | "
            f"Kelly=${signal.kelly_size:.2f}",
        )

        # Balance snapshot before trade
        self.risk.pre_trade_snapshot()
        if not self.dry_run:
            self._balance_before_buy = self.executor.get_balance()
        else:
            self._balance_before_buy = self.stats.bankroll

        # Lock: prevent duplicate submissions for this window
        self._trade_attempted = True

        # Execute buy
        start_time = time.time()
        result = self.executor.buy(
            token_id=token_id,
            amount_usd=signal.kelly_size,
            price=signal.market_price,
        )
        latency_ms = (time.time() - start_time) * 1000

        # ── Enhanced trade log ──────────────────────────────────
        secs_into = max(0, 300 - seconds_remaining)
        btc_trend = "UP" if signal.btc_delta_pct > 0 else "DN"
        cur_exp = self.risk.state.exposure_per_market.get(token_id, 0.0)
        try:
            ob = self.executor._call_bridge({"action": "orderbook", "tokenId": token_id, "side": "SELL"})
            ob_ask = ob.get("bestAsk", {})
            ob_depth = ob.get("totalAskDepth", 0.0)
            ask_str = f"ask=${float(ob_ask.get('price', 0)):.2f} depth=${ob_depth:.2f}" if ob_ask else "ask=null depth=0"
        except:
            ask_str = "orderbook_error"
        fill_str = f"filled={result.shares:.2f}sh@${(result.amount_usd/result.shares):.4f}" if result.success and result.shares > 0 else f"{result.error or 'status=400'}"
        print(f"  [trade_log] time={secs_into:.0f}s {ask_str} prob={signal.true_prob:.1%} "
              f"edge={signal.edge:.1%} trend={btc_trend} kelly=${signal.kelly_size:.2f} "
              f"spend=${result.amount_usd:.2f} exposure=${cur_exp:.2f} "
              f"{'ALLOWED' if result.success else 'SKIPPED'} {fill_str}")

        if result.success:
            # Trade filled — send Telegram alert
            try:
                ts = int(slug.split("-")[-1])
                wstart = dt.datetime.fromtimestamp(ts) - dt.timedelta(hours=4)
                wend = wstart + dt.timedelta(minutes=5)
                window_str = f"{wstart:%H:%M} - {wend:%H:%M}"
            except:
                window_str = ""
            self.telegram.trade_alert(
                side=signal.side, price=result.price, amount=result.amount_usd,
                market_slug=slug, dry_run=self.dry_run, edge=signal.edge,
                kelly_size=signal.kelly_size, window_time=window_str,
                btc_delta=signal.btc_delta_pct,
            )

            self._traded = True
            self._trade_side = signal.side
            self._trade_price = result.price
            self._trade_cost = result.amount_usd
            self._trade_shares = result.shares
            self._trade_token_id = result.token_id
            self._trade_signal = signal

            # Update stats and risk
            self.stats.hourly.record_trade(signal.edge, signal.btc_delta_pct)
            self.risk.record_trade_opened(result.amount_usd, token_id=token_id, window_slug=slug)

            # Log entry
            self.tracker.log_trade_entry(
                window_ts=self._current_window,
                side=signal.side,
                entry_price=result.price,
                entry_shares=result.shares,
                entry_cost=result.amount_usd,
                edge=signal.edge,
                prob=signal.true_prob,
                btc_delta=signal.btc_delta_pct,
                seconds_remaining=seconds_remaining,
                latency_ms=latency_ms,
            )

            # Signal log
            self.tracker.log_signal(
                window_ts=self._current_window,
                btc_price=0,
                opening_price=self._opening_price,
                up_price=0,
                down_price=0,
                seconds_remaining=seconds_remaining,
                side=signal.side,
                true_prob=signal.true_prob,
                market_price=signal.market_price,
                edge=signal.edge,
                kelly_size=signal.kelly_size,
                action="traded",
                fill_price=result.price,
                slippage=result.price - signal.market_price,
            )
        else:
            # Trade failed
            self._consecutive_buy_failures += 1
            self.tracker.log("error", f"Buy failed: {result.error}")

            # Detect uncertain submission — bridge may have timed out after order was sent
            err_lower = (result.error or "").lower()
            clean_no_fill = err_lower == "no_fill"
            is_uncertain = not clean_no_fill and any(kw in err_lower for kw in [
                "timed out", "timeout", "connection", "network",
                "no output",
            ])
            if not result.success and is_uncertain and token_id:
                self._unknown_submission = {
                    "side": signal.side,
                    "price": signal.market_price,
                    "amount": signal.kelly_size,
                    "token_id": token_id,
                    "slug": slug,
                    "signal": signal,
                    "actual_cost": 0.0,  # Will be set by balance drift
                    "sync_window": 0,
                    "last_sync_bal": 0.0,
                    "created_at": time.time(),
                }
                print(f"  ⚠️  UNKNOWN_SUBMISSION — {signal.side} ${signal.kelly_size:.2f} "
                      f"at ${signal.market_price:.3f} (may have filled)")
            else:
                self._unknown_submission = {}

            self.tracker.log_signal(
                window_ts=self._current_window,
                btc_price=0,
                opening_price=self._opening_price,
                up_price=0,
                down_price=0,
                seconds_remaining=seconds_remaining,
                side=signal.side,
                true_prob=signal.true_prob,
                market_price=signal.market_price,
                edge=signal.edge,
                kelly_size=signal.kelly_size,
                action="failed",
                skip_reason=result.error,
            )

            if self._consecutive_buy_failures >= self._HALT_AFTER_FAILURES:
                self._clob_halted = True
                self.telegram.risk_alert(
                    f"CLOB halted after {self._consecutive_buy_failures} "
                    f"consecutive buy failures"
                )

    # ── Position monitoring ────────────────────────────────────────

    def _monitor_position(self, btc_price: float, seconds_remaining: float, now: float):
        """Monitor an open position — check for early profit-taking opportunities."""
        if self._opening_price <= 0:
            return

        btc_delta_pct = ((btc_price - self._opening_price) / self._opening_price) * 100
        updated_prob = estimate_true_probability(btc_delta_pct, seconds_remaining)

        if self._trade_side == "DOWN":
            our_prob = 1.0 - updated_prob
        else:
            our_prob = updated_prob

        # Throttled position check
        if now - self._last_position_check < POSITION_CHECK_INTERVAL:
            if now - self._last_status_print >= STATUS_PRINT_INTERVAL:
                self._last_status_print = now
                self._print_hold_status(btc_delta_pct, our_prob, seconds_remaining)
            return

        self._last_position_check = now

        # Get current sell price for tracking
        if self.dry_run:
            current_sell_price = round(max(our_prob, 0.01), 2)
        else:
            sell_probe = round(self._trade_shares * self._trade_price, 2)
            current_sell_price = self.executor.get_market_price(
                self._trade_token_id, "SELL", max(sell_probe, 1.0)
            )

        if current_sell_price > 0:
            self._last_sell_price_seen = current_sell_price
            self.tracker.update_hold_stats(our_prob, current_sell_price)

            # === HOLD TO RESOLUTION — no early exit ===
            # NOTE: Early exit disabled intentionally. For 5-min binary markets,
            # holding to full resolution maximizes profit. The 92% win rate session
            # proved this — every trade rode to full payout.
            # Stop-loss is also disabled. A -50% position can reverse to +100% in seconds.
            
            # Only show status line, never early exit
            self._print_hold_status(btc_delta_pct, our_prob, seconds_remaining)

    def _early_exit(self, sell_price: float, reason: str):
        """Sell position early to take profit before window resolution."""
        print(f"\n  💰 EARLY EXIT: {reason}")

        result = self.executor.sell(
            token_id=self._trade_token_id,
            shares=self._trade_shares,
            price=sell_price,
        )

        if result.success:
            profit = (result.amount_usd if hasattr(result, 'amount_usd') and result.amount_usd > 0
                      else self._trade_shares * sell_price) - self._trade_cost
            self.stats.record_win(profit)
            self.risk.record_trade_closed(profit)
            emoji = "🟢"

            print(f"  {emoji} SOLD: {self._trade_side} {self._trade_shares:.0f} shares "
                  f"@ ${sell_price:.3f} = ${self._trade_shares * sell_price:.2f} | "
                  f"P&L: ${profit:+.2f} | Reason: {reason}")

            self.tracker.log_trade_resolve(
                btc_final_price=0,
                opening_price=self._opening_price,
                won=True,
                profit=profit,
                resolution_method=f"early_exit_{reason.replace(' ', '_')}",
            )
        else:
            print(f"  ⚠️  Early exit SELL failed: {result.error} — holding to resolution")
            return

        # Reset trade state
        self._traded = False
        self._trade_side = ""
        self._trade_price = 0.0
        self._trade_cost = 0.0
        self._trade_shares = 0.0
        self._trade_token_id = ""
        self._trade_signal = None

    # ── Window management ──────────────────────────────────────────

    def _on_new_window(self, window_ts: int, closing_btc_price: float = 0.0):
        """Handle transition to a new 5-minute window."""
        if self._current_window > 0:
            # Record closing delta for rolling vol
            if self._opening_price > 0 and closing_btc_price > 0:
                closing_delta = abs(
                    (closing_btc_price - self._opening_price) / self._opening_price * 100
                )
                self._recent_window_deltas.append(closing_delta)
                if len(self._recent_window_deltas) > self._rolling_vol_windows:
                    self._recent_window_deltas.pop(0)

            # Record window stats
            self.stats.hourly.record_window(self._traded)

            # Resolve trade if holding
            if self._traded:
                self._resolve_trade(closing_btc_price)
            elif self._last_tick_context:
                # Log no-trade signal
                ctx = self._last_tick_context
                skip_reason = get_skip_reason(
                    btc_price=ctx["btc_price"],
                    opening_price=self._opening_price,
                    up_market_price=ctx["up_price"],
                    down_market_price=ctx["down_price"],
                    seconds_remaining=ctx["seconds_remaining"],
                    config=self.strategy_config,
                    realized_vol=self._compute_realized_vol(),
                )
                sig = ctx.get("signal")
                self.tracker.log_signal(
                    window_ts=ctx["window_ts"],
                    btc_price=ctx["btc_price"],
                    opening_price=self._opening_price,
                    up_price=ctx["up_price"],
                    down_price=ctx["down_price"],
                    seconds_remaining=ctx["seconds_remaining"],
                    side=sig.side if sig else "",
                    true_prob=sig.true_prob if sig else 0.0,
                    market_price=sig.market_price if sig else 0.0,
                    edge=sig.edge if sig else 0.0,
                    kelly_size=sig.kelly_size if sig else 0.0,
                    action="no_signal",
                    skip_reason=skip_reason,
                )

            # Sync real balance at window boundary
            if not self.dry_run and self.executor._initialized:
                live_bal = self.executor.get_balance()
                if live_bal > 0:
                    drift = abs(live_bal - self.stats.bankroll)
                    if drift > 0.50:
                        print(f"  🔄 Balance sync: ${self.stats.bankroll:.2f} → "
                              f"${live_bal:.2f} (drift ${drift:.2f})")
                        if self._unknown_submission:
                            # Unknown submission pending — reconcile P&L correctly
                            attempt = self._unknown_submission.get("amount", 0)
                            if live_bal > self.stats.bankroll:
                                # Balance increased — likely settlement payout
                                # Use actual_cost (recorded from first drift) or fallback to attempt
                                actual_cost = self._unknown_submission.get("actual_cost", attempt)
                                realized_pnl = drift - actual_cost
                                label = "WON" if realized_pnl >= 0 else "LOST"
                                print(f"  📊 Reconciled unknown fill ({label}) P&L=${realized_pnl:+.2f}")
                                self.telegram.send(
                                    f"📊 *Reconciled Position* — {label}\n"
                                    f"Cost: *${actual_cost:.2f}* | Payout: *${drift:.2f}* | "
                                    f"P&L: *${realized_pnl:+.2f}* | Balance: *${live_bal:.2f}*"
                                )
                                if realized_pnl >= 0:
                                    self.stats.record_win(realized_pnl)
                                else:
                                    self.stats.record_loss(abs(realized_pnl))
                                self._unknown_submission = {}
                            else:
                                # Balance decreased — record actual spent cost from drift
                                actual_cost = drift
                                self._unknown_submission["actual_cost"] = actual_cost
                                self._unknown_submission["last_sync_bal"] = live_bal
                                self._unknown_submission["sync_window"] = self._current_window
                                print(f"  📌 Unknown submission pending — cost=${actual_cost:.2f} "
                                      f"(silent bankroll update)")
                        elif live_bal > self.stats.bankroll:
                            self.telegram.win_alert(live_bal - self.stats.bankroll, live_bal)
                            self.stats.record_win(live_bal - self.stats.bankroll)
                        else:
                            self.telegram.loss_alert(self.stats.bankroll - live_bal, live_bal)
                            self.stats.record_loss(drift)
                    elif self._unknown_submission and not self._traded:
                        # No balance drift — check if submission's market has resolved
                        sub_slug = self._unknown_submission.get("slug", "")
                        sub_token = self._unknown_submission.get("token_id", "")
                        actual_cost = self._unknown_submission.get("actual_cost", 0)
                        created = self._unknown_submission.get("created_at", 0)
                        elapsed = time.time() - created if created > 0 else 0

                        # Query exchange data for resolution
                        resolved = False
                        winner = None
                        try:
                            sm = self.executor._call_bridge({
                                "action": "simplified_markets",
                            }) if hasattr(self.executor, '_call_bridge') else {}
                            all_markets = sm.get("data", []) if isinstance(sm, dict) else []
                            for m in all_markets:
                                if not m.get("closed"):
                                    continue
                                for t in m.get("tokens", []):
                                    if t.get("token_id", "") == sub_token:
                                        resolved = True
                                        winner = t.get("winner", False)
                                        break
                                if resolved:
                                    break
                        except:
                            pass

                        if not resolved and elapsed < 900:
                            # Market not resolved yet — keep pending
                            pass
                        elif resolved:
                            if actual_cost > 0 and winner is False:
                                # Market resolved, position lost
                                realized_pnl = -actual_cost
                                print(f"  📊 Reconciled unknown fill (LOST) P&L=${realized_pnl:+.2f}")
                                self.telegram.send(
                                    f"📊 *Reconciled Position* — LOST\n"
                                    f"Cost: *${actual_cost:.2f}* | Payout: *$0.00* | "
                                    f"P&L: *${realized_pnl:+.2f}* | Balance: *${live_bal:.2f}*"
                                )
                                self.stats.record_loss(actual_cost)
                                self._unknown_submission = {}
                            elif actual_cost > 0 and winner is True:
                                # Market resolved, position won — balance should increase next
                                print(f"  📌 Winning position pending — settlement balance pending")
                            else:
                                # No position found — no fill
                                print(f"  📌 Unknown submission expired — no fill (market resolved)")
                                self._unknown_submission = {}
                        elif elapsed > 900:
                            # Fallback: 15 min timeout
                            if actual_cost > 0:
                                realized_pnl = -actual_cost
                                print(f"  📊 Reconciliation expired - assumed loss P&L=${realized_pnl:+.2f}")
                                self.stats.record_loss(actual_cost)
                            self._unknown_submission = {}
                    self.stats.bankroll = live_bal
                    self.risk.update_balance(live_bal)

            # Send window summary notification
            window_end = time.strftime("%H:%M", time.gmtime(self._current_window + 300 - 14400))
            window_start = time.strftime("%H:%M", time.gmtime(self._current_window - 14400))
            btc_delta_str = f"{closing_delta:.3f}%" if closing_btc_price > 0 and self._opening_price > 0 else "N/A"
            if self._traded:
                self.telegram.send(
                    f"📊 *{window_start} - {window_end}* | BTC Δ {btc_delta_str}\n"
                    f"Trade: *{self._trade_side}* ✅ | Balance: *${self.stats.bankroll:.2f}*"
                )
            else:
                self.telegram.send(
                    f"📊 *{window_start} - {window_end}* | BTC Δ {btc_delta_str}\n"
                    f"Trade: No signal | Balance: *${self.stats.bankroll:.2f}*"
                )

            # CLOB circuit breaker auto-recovery
            if self._clob_halted and not self.dry_run and self.executor._initialized:
                try:
                    self.executor.client.get_ok()
                    self._clob_halted = False
                    self._consecutive_buy_failures = 0
                    print("  ✅ CLOB recovered — resuming trades")
                except Exception:
                    pass

        # Reset for new window
        self._current_window = window_ts
        self._opening_price = 0.0
        self._traded = False
        self._trade_attempted = False
        self._trade_side = ""
        self._trade_price = 0.0
        self._trade_cost = 0.0
        self._trade_shares = 0.0
        self._trade_token_id = ""
        self._trade_signal = None
        self._last_position_check = 0.0
        self._last_sell_price_seen = 0.0
        self._cached_up = 0.50
        self._cached_down = 0.50
        self._price_last_fetched = 0.0
        self._balance_before_buy = 0.0
        # Keep _unknown_submission — it persists across windows until resolved

        t = time.strftime("%H:%M:%S", time.localtime(window_ts))
        print(f"\n{'─' * 55}")
        print(f"🕐 {t} | Trades: {self.stats.total_trades} | "
              f"W/L: {self.stats.wins}/{self.stats.losses} | "
              f"P&L: ${self.stats.total_pnl:+.2f} | "
              f"Bankroll: ${self.stats.bankroll:.2f}")
        if self.risk.state.halted:
            print(f"⚠️  HALTED: {self.risk.state.halt_reason}")
        print(f"{'─' * 55}")

    def _resolve_trade(self, closing_btc_price: float):
        """Clear trade state — real P&L comes from balance sync only."""
        self._traded = False
        self._trade_side = ""
        self._trade_cost = 0.0
        self._trade_shares = 0.0
        self._trade_token_id = ""
        self._trade_signal = None
        self.risk.record_trade_closed(0)
        print(f"  📋 Trade state cleared — waiting for balance sync for real P&L")

        # Track for daily summary
        self._daily_trades += 1

    # ── Helpers ────────────────────────────────────────────────────

    def _compute_realized_vol(self) -> float:
        """Rolling standard deviation of recent window closing deltas."""
        min_samples = max(6, self._rolling_vol_windows // 2)
        if len(self._recent_window_deltas) >= min_samples:
            vol = statistics.stdev(self._recent_window_deltas)
            return max(self._vol_floor, min(self._vol_cap, vol))
        return self._vol_fallback

    def _get_market_prices(self, btc_price: float, seconds_remaining: float) -> tuple:
        """Get current UP/DOWN market prices."""
        if self.dry_run or not self.executor._initialized:
            # Simulate prices from BTC movement
            if self._opening_price <= 0:
                return 0.50, 0.50
            delta_pct = (btc_price - self._opening_price) / self._opening_price
            time_factor = 1 - (seconds_remaining / PERIOD_SECONDS[self.period])
            lag_factor = min(time_factor * 0.7, 0.85)
            implied = 0.5 + lag_factor * math.tanh(delta_pct * 500) * 0.45
            up = round(min(max(implied, 0.02), 0.98), 3)
            return up, round(1.0 - up, 3)

        now = time.time()
        if now - self._price_last_fetched < PRICE_REFRESH_SECONDS:
            return self._cached_up, self._cached_down

        try:
            market = get_current_market(self.period)
            if not market:
                return self._cached_up, self._cached_down

            probe_amount = 5.0
            up_price = self.executor.get_market_price(market.token_id_up, "BUY", probe_amount)
            down_price = self.executor.get_market_price(market.token_id_down, "BUY", probe_amount)

            if up_price <= 0 and down_price <= 0:
                return self._cached_up, self._cached_down
            if up_price <= 0:
                up_price = round(1.0 - down_price, 3)
            if down_price <= 0:
                down_price = round(1.0 - up_price, 3)

            self._cached_up = up_price
            self._cached_down = down_price
            self._price_last_fetched = now
        except Exception:
            pass

        return self._cached_up, self._cached_down

    def _print_status(self, btc_price: float, seconds_remaining: float):
        """Print periodic status line."""
        if self._opening_price <= 0:
            return
        delta = ((btc_price - self._opening_price) / self._opening_price * 100)
        d = "↑" if delta > 0 else "↓" if delta < 0 else "→"

        if self._traded:
            state = "HOLDING"
        elif self._opening_price > 0 and abs(delta) < self.strategy_config.min_btc_delta:
            state = f"ΔSMALL ({abs(delta):.3f}%<{self.strategy_config.min_btc_delta:.3f}%)"
        else:
            state = "IDLE"

        n = len(self._recent_window_deltas)
        vol_label = f"{self._compute_realized_vol():.3f}({'r' if n >= 6 else f'fb,n={n}'})"
        print(
            f"  ⏱  T-{seconds_remaining:5.1f}s | "
            f"BTC ${btc_price:,.2f} {d}{abs(delta):.3f}% | "
            f"UP ${self._cached_up:.3f} DN ${self._cached_down:.3f} | "
            f"vol={vol_label} | P&L ${self.stats.total_pnl:+.2f} [{state}]"
        )

    def _print_hold_status(self, btc_delta: float, our_prob: float, seconds_remaining: float):
        """Print position monitoring status."""
        d = "↑" if btc_delta > 0 else "↓" if btc_delta < 0 else "→"
        current_value = self._trade_shares * self._last_sell_price_seen if self._last_sell_price_seen > 0 else 0
        unrealized_pnl = current_value - self._trade_cost
        return_pct = (
            (self._last_sell_price_seen - self._trade_price) / self._trade_price
            if self._trade_price > 0 and self._last_sell_price_seen > 0
            else 0
        )

        pnl_emoji = "📈" if unrealized_pnl > 0 else "📉"
        print(
            f"  {pnl_emoji} T-{seconds_remaining:5.1f}s | "
            f"BTC {d}{abs(btc_delta):.3f}% | "
            f"Prob: {our_prob:.2f} | "
            f"Sell: ${self._last_sell_price_seen:.3f} | "
            f"PnL: ${unrealized_pnl:+.2f} ({return_pct:+.0%})"
        )

    def _check_hourly_summary(self):
        """Check if it's time for an hourly summary."""
        current_hour = int(time.time() // 3600)
        if current_hour != self._last_hour_check:
            self._last_hour_check = current_hour
            # Send hourly summary if any trades happened
            if self.stats.hourly.trades > 0:
                self.telegram.hourly_summary(
                    self.stats.hourly.to_dict(),
                    self.stats.to_dict(),
                )
                self.tracker.log("info", "Hourly summary sent")

            # Daily summary check
            current_day = int(time.time() // 86400)
            if current_day != self._last_daily_check:
                self._last_daily_check = current_day
                if self._daily_trades > 0:
                    daily_dict = {
                        "trades": self._daily_trades,
                        "wins": self._daily_wins,
                        "losses": self._daily_losses,
                        "win_rate": (self._daily_wins / self._daily_trades * 100)
                            if self._daily_trades > 0 else 0,
                        "pnl": self._daily_pnl,
                    }
                    self.telegram.daily_summary(self.stats.to_dict(), daily_dict)
                # Reset daily counters
                self._daily_trades = 0
                self._daily_wins = 0
                self._daily_losses = 0
                self._daily_pnl = 0.0
            self.stats.hourly.reset()


# ── CLI Entry Point ─────────────────────────────────────────────────


def confirm_live_trading() -> bool:
    """Require explicit confirmation before live trading."""
    print("\n" + "!" * 55)
    print("⚠️  LIVE TRADING MODE")
    print("!")
    print("  You are about to trade REAL MONEY on Polymarket.")
    print("  Each trade is an all-or-nothing bet — shares pay $1 or $0.")
    print("  Even with an 80% win rate, losses are inevitable.")
    print("")
    print("  ONLY use money you can afford to lose entirely.")
    print("!" * 55)

    try:
        response = input("\nType 'yes' to confirm live trading: ").strip().lower()
        if response == "yes":
            print("✅ Live trading confirmed.\n")
            return True
        else:
            print("❌ Live trading cancelled. Use --mode paper for safe testing.\n")
            return False
    except (EOFError, KeyboardInterrupt):
        print("\n❌ Live trading cancelled.\n")
        return False


def main():
    parser = argparse.ArgumentParser(
        description="PolyBot — Polymarket BTC 5-Min Oracle Lag Scalper",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python bot.py --mode paper          Paper trading (safe, default)
  python bot.py --mode live           Live trading (requires confirmation)
  python bot.py --test-clob           Test CLOB connection
  python bot.py --test-binance        Test Binance price feed
  python bot.py --test-all            Run all diagnostics
        """,
    )
    parser.add_argument(
        "--mode", choices=["paper", "live"], default="paper",
        help="Trading mode: paper (simulated) or live (real trades)"
    )
    parser.add_argument(
        "--test-clob", action="store_true",
        help="Test Polymarket CLOB connection and exit"
    )
    parser.add_argument(
        "--test-binance", action="store_true",
        help="Test Binance price feed and exit"
    )
    parser.add_argument(
        "--test-all", action="store_true",
        help="Run all diagnostic tests and exit"
    )

    args = parser.parse_args()

    # Load environment
    load_dotenv()

    # Handle test commands
    if args.test_binance or args.test_all:
        print("=" * 55)
        print("  BINANCE PRICE FEED TEST")
        print("=" * 55)
        feed = BinancePriceFeed()
        success = feed.test_connection()
        if success:
            print("\n✅ Binance price feed is working.")
        else:
            print("\n❌ Binance price feed test FAILED.")

    if args.test_clob or args.test_all:
        print("\n" + "=" * 55)
        print("  POLYMARKET CLOB TEST")
        print("=" * 55)
        executor = Executor(
            private_key=os.getenv("POLY_PRIVATE_KEY", ""),
            funder_address=os.getenv("FUNDER_ADDRESS", ""),
            dry_run=False,
        )
        success = executor.test_connection()
        if success:
            print("\n✅ Polymarket CLOB connection working.")
        else:
            print("\n❌ Polymarket CLOB connection FAILED.")

        print("\n" + "=" * 55)
        print("  MARKET DISCOVERY TEST")
        print("=" * 55)
        test_market_discovery()

    if args.test_binance or args.test_clob or args.test_all:
        print("\n" + "=" * 55)
        print("  Diagnostics complete.")
        print("=" * 55)
        return

    # Main bot mode
    mode = args.mode

    # Live trading safety confirmation (skip if SKIP_CONFIRM=1 for cron/automation)
    if mode == "live" and not os.environ.get("SKIP_CONFIRM") == "1":
        if not confirm_live_trading():
            sys.exit(0)

    bot = PolyBot(mode=mode)
    try:
        bot.start()
    except KeyboardInterrupt:
        print("\n\n⏹️  Bot stopped.")

    # Print final session summary
    session_start = (
        bot._session_start_time if hasattr(bot, '_session_start_time')
        else time.time()
    )
    summary_stats = {
        "start_time": session_start,
        "bankroll": bot.stats.bankroll,
        "pnl": bot.stats.total_pnl,
        "total_trades": bot.stats.total_trades,
        "wins": bot.stats.wins,
        "losses": bot.stats.losses,
        "win_rate": bot.stats.win_rate,
        "consecutive_losses": bot.stats.consecutive_losses,
    }
    bot.tracker.session_summary(summary_stats)
    bot.telegram.status_update(summary_stats)


if __name__ == "__main__":
    main()
