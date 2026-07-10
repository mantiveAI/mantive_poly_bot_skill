"""Order executor for Polymarket CLOB.

All orders route through the complement engine (tight spreads, real volume).
Paper trading mode simulates fills without real blockchain transactions.
"""

import time
from dataclasses import dataclass
from typing import Optional


FILLED = "FILLED"
PARTIAL = "PARTIAL"
MATCHED = "matched"
FAILED = "FAILED"

MIN_SHARES = 1.0
MIN_AMOUNT_USD = 1.00
MAX_BUY_PRICE = 0.99
MIN_BUY_PRICE = 0.05
POLY_MIN_NOTIONAL = 0.50


@dataclass
class OrderResult:
    """Result of a CLOB order."""

    success: bool
    order_id: str = ""
    status: str = FAILED
    side: str = ""
    price: float = 0.0
    amount_usd: float = 0.0
    shares: float = 0.0
    shares_remaining: float = 0.0
    token_id: str = ""
    error: str = ""
    dry_run: bool = True


def calculate_order_size(price: float, max_usd: float) -> tuple:
    """Calculate integer shares that produce a clean USD amount.

    Returns:
        (shares, spend) — shares as float, spend in USD.
    """
    if price <= 0 or max_usd <= 0:
        return 0.0, 0.0

    price_cents = round(price * 100)
    max_usd_cents = int(max_usd * 100)
    max_shares = max_usd_cents // price_cents if price_cents > 0 else 0

    if max_shares < MIN_SHARES:
        min_cost_cents = int(MIN_SHARES) * price_cents
        if min_cost_cents <= max_usd_cents:
            max_shares = int(MIN_SHARES)
        else:
            return 0.0, 0.0

    shares = int(max_shares)
    spend = shares * price_cents / 100.0

    if shares < MIN_SHARES:
        return 0.0, 0.0

    return float(shares), spend


class Executor:
    """Handles Polymarket CLOB order execution with paper trading support."""

    def __init__(
        self,
        private_key: str = "",
        funder_address: str = "",
        dry_run: bool = True,
    ):
        self.dry_run = dry_run
        self.private_key = private_key
        self.funder_address = funder_address
        self.client: Optional[object] = None
        self._initialized = False
        self._simulated_balance: float = 100.0
        self._simulated_positions: dict = {}
        self._bridge = None  # Node.js V2 bridge path

    def initialize(self) -> bool:
        """Initialize for live trading."""
        if self.dry_run:
            self._initialized = True
            print("[executor] Initialized (PAPER TRADING — no real orders)")
            return True

        if not self.private_key:
            print("[executor] No private key configured")
            return False

        if not self.funder_address:
            print("[executor] No funder address configured")
            return False

        import os as _os
        bridge_path = _os.path.join(_os.path.dirname(__file__), "order_bridge.js")
        if not _os.path.exists(bridge_path):
            print(f"[executor] Bridge not found: {bridge_path}")
            return False
        self._bridge = bridge_path

        # Keep Python client for balance/price queries (V2 preferred)
        self.client = None
        try:
            from py_clob_client_v2.client import ClobClient as ClobClientV2
            from py_clob_client_v2.constants import POLYGON
            c = ClobClientV2(
                host="https://clob.polymarket.com",
                key=self.private_key,
                chain_id=POLYGON,
                signature_type=1,
                funder=self.funder_address,
            )
            # V2 uses derive_api_key() - returns ApiCreds
            key_creds = c.derive_api_key()
            c.set_api_creds(key_creds)
            self.client = c
        except Exception as e:
            print(f"[executor] V2 client failed ({e}), trying V1 fallback...")
            try:
                from py_clob_client.client import ClobClient as ClobClientV1
                from py_clob_client.constants import POLYGON
                c = ClobClientV1(
                    host="https://clob.polymarket.com",
                    key=self.private_key,
                    chain_id=POLYGON,
                    signature_type=2,
                    funder=self.funder_address,
                )
                c.set_api_creds(c.create_or_derive_api_creds())
                self.client = c
            except Exception as e2:
                print(f"[executor] V1 client also failed ({e2}) — using simulated balance")

        self._initialized = True
        print(f"[executor] Initialized (LIVE — Node.js V2 bridge)")
        print(f"[executor] Funder: {self.funder_address}")
        return True

    def _call_bridge(self, params: dict) -> dict:
        """Call the Node.js V2 order bridge."""
        import json, subprocess, os as _os
        payload = json.dumps({**params, "privateKey": self.private_key, "funderAddress": self.funder_address})
        cwd = _os.path.dirname(self._bridge)
        r = subprocess.run(["node", self._bridge], input=payload, capture_output=True, text=True, timeout=20, cwd=cwd)
        if r.returncode == 0 and r.stdout.strip():
            return json.loads(r.stdout.strip())
        err = r.stderr.strip() or "no output"
        print(f"[bridge] FAILED: rc={r.returncode} stderr={err[:200]}")
        return {"success": False, "error": err}

    def get_balance(self) -> float:
        """Get USDC balance — uses V1 Python client first, falls back to Node.js bridge."""
        if self.dry_run or not self._initialized:
            return self._simulated_balance
        # Try V1 Python client first (fast)
        try:
            from py_clob_client.clob_types import BalanceAllowanceParams, AssetType
            params = BalanceAllowanceParams(asset_type=AssetType.COLLATERAL)
            bal = self.client.get_balance_allowance(params)
            b = float(bal.get("balance", 0)) / 1e6
            if b > 0:
                return b
        except:
            pass
        # Fallback to Node.js bridge (slower but accurate)
        try:
            result = self._call_bridge({"action": "balance"})
            b = float(result.get("balance", 0))
            if b > 0:
                return b
        except:
            pass
        # Last resort: known zero
        return 0.0

    def get_market_price(self, token_id: str, side: str, amount_usd: float) -> float:
        """Get market price — uses Python client (V1 works for price)."""
        if self.dry_run or not self._initialized:
            import random
            return round(max(0.02, min(0.98, 0.50 + random.uniform(-0.05, 0.05))), 3)
        try:
            from py_clob_client.clob_types import OrderType
            price = self.client.calculate_market_price(
                token_id=token_id, side=side, amount=amount_usd, order_type=OrderType.GTC)
            return float(price) if price else 0.0
        except:
            return 0.0

    def buy(
        self,
        token_id: str,
        amount_usd: float,
        price: float = 0.0,
        max_price: float = MAX_BUY_PRICE,
    ) -> OrderResult:
        """Buy shares via CLOB limit order (GTC).

        Args:
            token_id: CLOB token ID to buy
            amount_usd: USD amount to spend
            price: Expected price (0 = fetch from market)
            max_price: Maximum acceptable price

        Returns:
            OrderResult with fill details.
        """
        amount_usd = round(float(amount_usd), 2)

        if amount_usd < MIN_AMOUNT_USD:
            return OrderResult(
                success=False,
                side="BUY",
                token_id=token_id,
                error=f"Amount ${amount_usd:.2f} below minimum ${MIN_AMOUNT_USD:.2f}",
                dry_run=self.dry_run,
            )

        # Paper trading simulation
        if self.dry_run:
            fill_price = price if price > 0 else 0.52
            shares, spend = calculate_order_size(fill_price, amount_usd)

            if shares <= 0:
                return OrderResult(
                    success=False,
                    side="BUY",
                    token_id=token_id,
                    error=f"Cannot buy: price=${fill_price:.2f}, amount=${amount_usd:.2f}",
                    dry_run=True,
                )

            self._simulated_balance -= spend
            self._simulated_positions[token_id] = (shares, fill_price)

            print(f"  [PAPER BUY] {shares:.0f} shares @ ${fill_price:.3f} = ${spend:.2f}")
            return OrderResult(
                success=True,
                order_id=f"paper_{int(time.time())}",
                status=FILLED,
                side="BUY",
                price=fill_price,
                amount_usd=spend,
                shares=shares,
                token_id=token_id,
                dry_run=True,
            )

        # Live trading
        if not self._initialized:
            return OrderResult(
                success=False,
                side="BUY",
                token_id=token_id,
                error="Executor not initialized",
                dry_run=False,
            )

        try:

            # Get market price if not provided
            if price <= 0:
                price = self.get_market_price(token_id, "BUY", amount_usd)
                if price <= 0:
                    return OrderResult(
                        success=False,
                        side="BUY",
                        token_id=token_id,
                        error="Could not get market price",
                        dry_run=False,
                    )

            if price > max_price:
                return OrderResult(
                    success=False,
                    side="BUY",
                    token_id=token_id,
                    error=f"Price ${price:.3f} exceeds max ${max_price:.3f}",
                    price=price,
                    dry_run=False,
                )

            if price < MIN_BUY_PRICE:
                return OrderResult(
                    success=False,
                    side="BUY",
                    token_id=token_id,
                    error=f"Price ${price:.3f} below min ${MIN_BUY_PRICE:.2f}",
                    price=price,
                    dry_run=False,
                )

            # Calculate order size — minimum 5 shares (exchange minimum for limit/IOC orders)
            min_shares = 5
            min_spend = max(price * min_shares, 1.00)
            actual_spend = min(min_spend, self.get_balance())
            if actual_spend < min_spend:
                return OrderResult(
                    success=False,
                    side="BUY",
                    token_id=token_id,
                    error=f"Balance insufficient for {min_shares} shares at ${price:.3f} (need ${min_spend:.2f})",
                    price=price,
                    dry_run=False,
                )
            actual_spend = min_spend
            # Round up shares to meet minimum spend without exceeding balance
            raw_shares = actual_spend / price if price > 0 else 0
            import math
            shares = int(math.ceil(raw_shares)) if raw_shares > 0 else 0
            spend = round(shares * price, 2)
            total_usd = min(spend, self.get_balance())
            if total_usd < 1.00:
                return OrderResult(
                    success=False,
                    side="BUY",
                    token_id=token_id,
                    error=f"Price ${price:.3f} too cheap - minimum $1.00 not reachable",
                    price=price,
                    dry_run=False,
                )
            shares = int(total_usd / price) if price > 0 else 0
            spend = round(shares * price, 2)

            # FAK — Fill-And-Kill. Fills what's available, cancels rest.

            # ── Pre-trade validation ──────────────────────────────────
            validations = []
            # 1. BUY amount format (dollars)
            if spend <= 0:
                validations.append(f"BUY amount ${spend:.2f} is not positive")
            # 2. Price check
            if price <= 0:
                validations.append(f"Price ${price:.3f} invalid")

            # Use live best ask for BUY execution price
            exec_price = MAX_BUY_PRICE
            import time as _time
            ob_ts = _time.time()
            orderbook_data = {}
            try:
                ob = self._call_bridge({"action": "orderbook", "tokenId": token_id, "side": "SELL"})
                best_ask = ob.get("bestAsk")
                best_bid = ob.get("bestBid")
                orderbook_data = {
                    "best_bid": float(best_bid["price"]) if best_bid else None,
                    "best_ask": float(best_ask["price"]) if best_ask else None,
                    "bid_depth": ob.get("totalBidDepth", 0),
                    "ask_depth": ob.get("totalAskDepth", 0),
                    "bid_levels": ob.get("bidLevels", 0),
                    "ask_levels": ob.get("askLevels", 0),
                }
                if best_ask and float(best_ask.get("price", 0)) > 0:
                    ask_price = float(best_ask["price"])
                    exec_price = min(ask_price, MAX_BUY_PRICE)
            except Exception as e:
                print(f"[validate] Orderbook fetch failed: {e}")

            rounded_price = round(exec_price, 2)
            submit_ts = _time.time()

            # Log execution details
            print(f"  [exec] token={token_id[:20]}...")
            print(f"  [exec] ob_ts={ob_ts:.3f} submit_ts={submit_ts:.3f} "
                  f"bid={orderbook_data.get('best_bid','?')} ask={orderbook_data.get('best_ask','?')} "
                  f"bid_depth=${orderbook_data.get('bid_depth',0):.2f} ask_depth=${orderbook_data.get('ask_depth',0):.2f}")
            print(f"  [exec] submit_price=${rounded_price:.2f} submit_amount=${spend:.2f} order_type=FAK")

            # 3. 40% balance cap sizing
            bal = self.get_balance()
            cap_pct = 0.40
            bal_cap = bal * cap_pct
            kelly_size = amount_usd
            final_spend = min(spend, bal_cap, bal)
            market_min = max(price * min_shares, MIN_AMOUNT_USD)
            sz_log = (f"  [size] market_min=${market_min:.2f} kelly=${kelly_size:.2f} final=${final_spend:.2f} ({shares}sh) "
                      f"bal=${bal:.2f} 40%cap=${bal_cap:.2f} "
                      f"{'ACCEPTED' if final_spend <= bal_cap else 'SKIPPED: exceeds 40% balance cap'}")
            print(sz_log)
            if final_spend > bal_cap:
                err = f"BUY ${final_spend:.2f} rejected - cap=${bal_cap:.2f} bal=${bal:.2f}"
                return OrderResult(success=False, side="BUY", token_id=token_id,
                    error=err, price=price, amount_usd=0, shares=0, dry_run=False)
            spend = final_spend
            # 4. Token ID check
            if not token_id or len(str(token_id)) < 10:
                validations.append(f"Invalid token_id: {token_id}")

            if validations:
                for v in validations:
                    print(f"  [validate] REJECTED: {v}")
                return OrderResult(success=False, side="BUY", token_id=token_id,
                    error="; ".join(validations), price=price, amount_usd=0, shares=0, dry_run=False)

            print(f"[buy] FAK at ${rounded_price:.2f} for ${spend:.2f} ({shares}sh @ model ${price:.3f})")

            result = self._call_bridge({
                "action": "buy",
                "tokenId": token_id,
                "price": rounded_price,
                "amount": spend,
                "side": "BUY",
            })
            print(f"[buy] Bridge result: filled={result.get('filledSize', 0):.2f} shares, status={result.get('status', 'UNKNOWN')}, success={result.get('success', False)}")
            clob_resp = result.get("_clob_response", {})
            print(f"  [clob] status={clob_resp.get('status','?')} orderID={(clob_resp.get('orderID','') or '')[:20]} "
                  f"taking={clob_resp.get('takingAmount','?')} making={clob_resp.get('makingAmount','?')} "
                  f"error={clob_resp.get('error','')[:100]}")

            filled_size = float(result.get("filledSize", 0))
            filled_amount = float(result.get("filledAmount", 0))
            bridge_success = result.get("success", False) or result.get("filled", False)

            if not bridge_success:
                return OrderResult(success=False, side="BUY", token_id=token_id, error="NO_FILL",
                    price=price, amount_usd=0, shares=0, dry_run=False)

            # Bridge says success — record actual filled position
            actual_shares = filled_size if filled_size > 0 else spend / rounded_price
            actual_cost = filled_amount if filled_amount > 0 else spend
            actual_price = actual_cost / actual_shares if actual_shares > 0 else rounded_price
            is_partial = filled_size > 0 and filled_size < (spend / rounded_price)
            print(f"  [fill] {actual_shares:.2f}sh @ ${actual_price:.4f} = ${actual_cost:.2f}" +
                  f" {'(PARTIAL)' if is_partial else '(FULL)'}")
            return OrderResult(success=True, order_id=result.get("orderID", ""), status=result.get("status", ""),
                side="BUY", price=actual_price, amount_usd=actual_cost, shares=actual_shares,
                token_id=token_id, dry_run=False)

        except Exception as e:
            return OrderResult(
                success=False,
                side="BUY",
                token_id=token_id,
                error=str(e),
                price=price,
                amount_usd=amount_usd,
                dry_run=False,
            )

    def sell(
        self,
        token_id: str,
        shares: float,
        price: float = 0.0,
    ) -> OrderResult:
        """Sell shares via CLOB market order.

        Args:
            token_id: CLOB token ID to sell
            shares: Number of shares to sell
            price: Expected price (0 = market)

        Returns:
            OrderResult with fill details.
        """
        if shares <= 0:
            return OrderResult(
                success=False,
                side="SELL",
                token_id=token_id,
                error="No shares to sell",
                dry_run=self.dry_run,
            )

        # Paper trading simulation
        if self.dry_run:
            sell_price = price if price > 0 else 0.48
            revenue = shares * sell_price

            if token_id in self._simulated_positions:
                held, _ = self._simulated_positions[token_id]
                remaining = max(0, held - shares)
                if remaining > 0:
                    self._simulated_positions[token_id] = (remaining, 0)
                else:
                    del self._simulated_positions[token_id]

            self._simulated_balance += revenue

            print(f"  [PAPER SELL] {shares:.0f} shares @ ${sell_price:.3f} = ${revenue:.2f}")
            return OrderResult(
                success=True,
                order_id=f"paper_sell_{int(time.time())}",
                status=FILLED,
                side="SELL",
                price=sell_price,
                amount_usd=revenue,
                shares=shares,
                token_id=token_id,
                dry_run=True,
            )

        # Live trading
        if not self._initialized:
            return OrderResult(
                success=False,
                side="SELL",
                token_id=token_id,
                error="Executor not initialized",
                dry_run=False,
            )

        # Check minimum notional
        if price > 0 and shares * price < POLY_MIN_NOTIONAL:
            return OrderResult(
                success=False,
                side="SELL",
                token_id=token_id,
                error=f"Notional ${shares * price:.2f} below ${POLY_MIN_NOTIONAL} minimum — hold to resolution",
                price=price,
                shares=shares,
                dry_run=False,
            )

        try:

            # Call Node.js V2 bridge — round prices to tick size
            rounded_price = round(price, 2)
            result = self._call_bridge({
                "action": "sell",
                "tokenId": token_id,
                "price": rounded_price,
                "amount": shares,
                "side": "SELL",
            })

            order_id = result.get("orderID", "")
            status = result.get("status", FAILED)
            fill_price = float(result.get("price", price))

            revenue = shares * fill_price

            return OrderResult(
                success=result.get("success", False) or status in (FILLED, PARTIAL, MATCHED),
                order_id=order_id,
                status=status,
                side="SELL",
                price=fill_price,
                amount_usd=revenue,
                shares=shares,
                token_id=token_id,
                dry_run=False,
            )

        except Exception as e:
            return OrderResult(
                success=False,
                side="SELL",
                token_id=token_id,
                error=str(e),
                price=price,
                shares=shares,
                dry_run=False,
            )

    def health_check(self) -> bool:
        """Ping CLOB health endpoint. Returns True if healthy."""
        if self.dry_run or not self._initialized:
            return True

        try:
            self.client.get_ok()
            return True
        except Exception:
            return False

    def test_connection(self) -> bool:
        """Test CLOB connection by checking health and balance.

        Returns:
            True if CLOB is reachable and credentials work.
        """
        print("[executor] Testing CLOB connection...")

        if not self.dry_run:
            if not self._initialized:
                if not self.initialize():
                    print("[executor] CLOB initialization FAILED")
                    return False

            try:
                # Health check
                self.client.get_ok()
                print("[executor] CLOB health check: OK")

                # Balance check
                balance = self.get_balance()
                print(f"[executor] USDC balance: ${balance:.2f}")

                # Address
                addr = self.client.get_address()
                print(f"[executor] Wallet address: {addr}")

                print("[executor] CLOB connection test PASSED")
                return True
            except Exception as e:
                print(f"[executor] CLOB connection test FAILED: {e}")
                return False
        else:
            print("[executor] Paper trading mode — skipping CLOB connection test")
            print("[executor] Set TRADE_MODE=live and configure credentials to test real CLOB")
            return True
