"""Risk management module for the Polymarket trading bot.

Enforces safety limits:
- Max trade size
- Max daily loss
- Max open positions
- Max consecutive losses → halt trading
- Balance-verified trading
"""

import time
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class RiskConfig:
    """Risk management configuration."""

    max_trade_size: float = 25.0         # Max USD per trade
    max_daily_loss: float = 25.0         # Stop if session loss exceeds this
    max_open_positions: int = 1          # Max simultaneous open positions
    max_consecutive_losses: int = 5      # Halt after this many losses in a row
    max_position_size: float = 25.0      # Max total exposure
    daily_loss_limit: float = 15.0       # Hard daily loss stop
    max_trades_per_market: int = 1       # Max entries per unique 5-min market
    cooldown_seconds: int = 0            # Cooldown between entries (0 = no cooldown)
    require_approval: bool = False       # Gate: require per-trade approval
    max_exposure_per_market: float = 999.0  # Overridden dynamically: min(Kelly, 25% balance)


@dataclass
class RiskState:
    """Tracks current risk state for the trading session."""

    session_start_balance: float = 0.0
    current_balance: float = 0.0
    daily_pnl: float = 0.0
    consecutive_losses: int = 0
    open_positions: int = 0
    total_exposure: float = 0.0
    session_start_time: float = field(default_factory=time.time)
    halted: bool = False
    halt_reason: str = ""

    # Track balance snapshots per trade for verification
    _pre_trade_balance: float = 0.0

    # ── New safety guards ─────────────────────────────────────
    entered_markets: set = field(default_factory=set)       # token_ids entered this session
    last_trade_time: float = 0.0                            # timestamp of last trade
    trades_per_market: dict = field(default_factory=dict)    # {token_id: count}
    exposure_per_market: dict = field(default_factory=dict)  # {token_id: total_usd}
    kill_switch_engaged: bool = False
    kill_switch_reason: str = ""


class RiskManager:
    """Manages risk limits and enforces safety checks before every trade."""

    def __init__(self, config: RiskConfig = None):
        self.config = config or RiskConfig()
        self.state = RiskState()

    def initialize(self, starting_balance: float):
        """Initialize risk tracking with the session's starting balance."""
        self.state.session_start_balance = starting_balance
        self.state.current_balance = starting_balance
        self.state.session_start_time = time.time()

    def update_balance(self, new_balance: float):
        """Update the tracked balance (called after real balance checks)."""
        self.state.current_balance = new_balance
        self.state.daily_pnl = new_balance - self.state.session_start_balance

        # Check daily loss limit
        if self.state.daily_pnl <= -self.config.daily_loss_limit:
            self.state.halted = True
            self.state.halt_reason = (
                f"Daily loss limit reached: ${self.state.daily_pnl:+.2f} "
                f"(limit: -${self.config.daily_loss_limit:.2f})"
            )

    def can_trade(self, trade_size: float, token_id: str = "", side: str = "",
                  window_slug: str = "", approval_granted: bool = False) -> tuple[bool, str]:
        """Check if a trade of the given size is allowed.

        Args:
            trade_size: USD amount to trade
            token_id: CLOB token ID for duplicate-entry check
            side: "UP" or "DOWN" for direction check
            window_slug: Market slug for duplicate-market check
            approval_granted: Whether user explicitly approved this trade

        Returns:
            (allowed: bool, reason: str)
        """
        # 0. Kill switch
        if self.state.kill_switch_engaged:
            return False, f"KILL SWITCH: {self.state.kill_switch_reason}"

        # 1. Approval gate
        if self.config.require_approval and not approval_granted:
            return False, "Approval required — set approval_granted=True or disable require_approval"

        # 2. Check if halted
        if self.state.halted:
            return False, f"Trading halted: {self.state.halt_reason}"

        # 3. Check daily loss limit
        if self.state.daily_pnl <= -self.config.daily_loss_limit:
            self.state.halted = True
            self.state.halt_reason = f"Daily loss limit breached: ${self.state.daily_pnl:+.2f}"
            return False, self.state.halt_reason

        # 4. Check max trade size
        if trade_size > self.config.max_trade_size:
            return False, (
                f"Trade size ${trade_size:.2f} exceeds max ${self.config.max_trade_size:.2f}"
            )

        # 5. Check max open positions
        if self.state.open_positions >= self.config.max_open_positions:
            return False, (
                f"Max open positions reached: {self.state.open_positions}"
            )

        # 6. Check max consecutive losses
        if self.state.consecutive_losses >= self.config.max_consecutive_losses:
            self.state.halted = True
            self.state.halt_reason = (
                f"Max consecutive losses reached: {self.state.consecutive_losses}"
            )
            return False, self.state.halt_reason

        # 7. Check position size vs balance
        if trade_size > self.state.current_balance:
            return False, (
                f"Trade size ${trade_size:.2f} exceeds balance ${self.state.current_balance:.2f}"
            )

        # 8. Duplicate-market guard (same window)
        if window_slug and window_slug in self.state.entered_markets:
            return False, f"Duplicate entry blocked — already traded in {window_slug}"

        # 9. Max trades per market
        if token_id:
            current_count = self.state.trades_per_market.get(token_id, 0)
            if current_count >= self.config.max_trades_per_market:
                return False, f"Max trades ({self.config.max_trades_per_market}) reached for this market"

        # 10. Max exposure per market
        if token_id:
            current_exposure = self.state.exposure_per_market.get(token_id, 0.0)
            new_total = current_exposure + trade_size
            if new_total > self.config.max_exposure_per_market:
                return False, (
                    f"Exposure ${new_total:.2f} exceeds max ${self.config.max_exposure_per_market:.2f} "
                    f"for this market"
                )

        # 11. Cooldown
        elapsed = time.time() - self.state.last_trade_time
        if elapsed < self.config.cooldown_seconds and self.state.last_trade_time > 0:
            remaining = self.config.cooldown_seconds - elapsed
            return False, f"Cooldown active — wait {remaining:.0f}s"

        return True, ""

    def engage_kill_switch(self, reason: str):
        """Emergency stop. Halts all trading."""
        self.state.kill_switch_engaged = True
        self.state.kill_switch_reason = reason
        self.state.halted = True
        self.state.halt_reason = f"KILL SWITCH: {reason}"
        print(f"  🔴 KILL SWITCH ENGAGED: {reason}")

    def pre_trade_snapshot(self):
        """Snapshot balance before a trade for post-trade verification."""
        self.state._pre_trade_balance = self.state.current_balance

    def record_trade_opened(self, cost: float, token_id: str = "", window_slug: str = ""):
        """Record that a trade was opened."""
        self.state.open_positions += 1
        self.state.total_exposure += cost
        self.state.last_trade_time = time.time()
        if window_slug:
            self.state.entered_markets.add(window_slug)
        if token_id:
            self.state.trades_per_market[token_id] = self.state.trades_per_market.get(token_id, 0) + 1
            self.state.exposure_per_market[token_id] = self.state.exposure_per_market.get(token_id, 0.0) + cost

    def record_trade_closed(self, profit: float, verified_balance: float = None):
        """Record that a trade was closed and update P&L.

        Args:
            profit: P&L of the trade (positive = win, negative = loss)
            verified_balance: Real balance from exchange (if available)
        """
        self.state.open_positions = max(0, self.state.open_positions - 1)
        self.state.total_exposure = max(0, self.state.total_exposure - abs(profit))

        if profit >= 0:
            self.state.consecutive_losses = 0
        else:
            self.state.consecutive_losses += 1

        if verified_balance is not None:
            self.update_balance(verified_balance)
        else:
            self.state.current_balance += profit
            self.state.daily_pnl = self.state.current_balance - self.state.session_start_balance

    def verify_fill(self, post_balance: float) -> tuple[bool, float]:
        """Verify a trade fill by comparing pre/post balance.

        Args:
            post_balance: Balance after the trade attempt

        Returns:
            (verified: bool, spent: float) where spent is the detected cost
        """
        spent = self.state._pre_trade_balance - post_balance
        # Trade must be at least $1 to be considered a real fill
        verified = spent > 1.0
        return verified, spent

    def daily_summary(self) -> dict:
        """Return daily risk summary for reporting."""
        elapsed = time.time() - self.state.session_start_time
        hours = elapsed / 3600

        return {
            "start_balance": self.state.session_start_balance,
            "current_balance": self.state.current_balance,
            "daily_pnl": self.state.daily_pnl,
            "open_positions": self.state.open_positions,
            "total_exposure": self.state.total_exposure,
            "consecutive_losses": self.state.consecutive_losses,
            "halted": self.state.halted,
            "halt_reason": self.state.halt_reason,
            "session_hours": round(hours, 1),
            "loss_limit_remaining": max(0, self.config.daily_loss_limit + self.state.daily_pnl),
        }
