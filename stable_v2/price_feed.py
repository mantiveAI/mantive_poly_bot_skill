"""
Real-time BTC price feed from Binance WebSocket.

Subscribes to BTCUSDT trade stream for tick-by-tick price updates.
Falls back to REST API polling if WebSocket fails.
"""

import json
import time
import threading
from dataclasses import dataclass, field
from typing import Optional, Callable

BINANCE_WS_URL = "wss://stream.binance.com:9443/ws/btcusdt@trade"
BINANCE_REST_URL = "https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT"
COINGECKO_URL = "https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd"


@dataclass
class PriceState:
    """Thread-safe container for current BTC price."""

    price: float = 0.0
    timestamp: float = 0.0
    source: str = "none"
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def update(self, price: float, source: str = "ws"):
        with self._lock:
            self.price = price
            self.timestamp = time.time()
            self.source = source

    def get(self) -> tuple:
        """Returns (price, age_in_seconds)."""
        with self._lock:
            return self.price, time.time() - self.timestamp

    @property
    def is_fresh(self) -> bool:
        """Price is considered fresh if < 5 seconds old."""
        _, age = self.get()
        return age < 5.0 and self.price > 0


class BinancePriceFeed:
    """Real-time BTC price via Binance WebSocket with REST fallback."""

    def __init__(self):
        self.state = PriceState()
        self._ws_thread: Optional[threading.Thread] = None
        self._running = False
        self._on_price: Optional[Callable] = None

    def start(self, on_price: Callable = None):
        """Start the price feed. Tries WebSocket first, falls back to REST."""
        self._on_price = on_price
        self._running = True
        self._ws_thread = threading.Thread(target=self._ws_loop, daemon=True)
        self._ws_thread.start()
        self._rest_poll_interval = 2.0  # Poll REST every 2 seconds for fresh price
        threading.Thread(target=self._rest_poll_loop, daemon=True).start()
        print("[price] BTC price feed starting... (REST fallback active)")

    def stop(self):
        """Stop the price feed."""
        self._running = False

    def _ws_loop(self):
        """WebSocket connection to Binance for real-time trades."""
        try:
            import websockets
            import asyncio

            async def connect():
                while self._running:
                    try:
                        async with websockets.connect(BINANCE_WS_URL) as ws:
                            print("[price] WebSocket connected to Binance")
                            while self._running:
                                msg = await asyncio.wait_for(ws.recv(), timeout=30)
                                data = json.loads(msg)
                                price = float(data.get("p", 0))
                                if price > 0:
                                    self.state.update(price, source="ws")
                                    if self._on_price:
                                        self._on_price(price)
                    except asyncio.TimeoutError:
                        continue
                    except Exception as e:
                        if self._running:
                            print(f"[price] WebSocket error: {e}, reconnecting in 3s...")
                            await asyncio.sleep(3)

            asyncio.run(connect())
        except ImportError:
            print("[price] websockets not available, using REST polling only")

    def _rest_poll_loop(self):
        """Fallback: poll Binance REST API every 2 seconds. Falls back to CoinGecko."""
        import urllib.request
        import json as _json
        time.sleep(3)  # Give WebSocket a head start
        sources = [
            ("Binance", BINANCE_REST_URL, lambda d: float(d.get("price", 0))),
            ("CoinGecko", COINGECKO_URL, lambda d: float(d.get("bitcoin", {}).get("usd", 0))),
        ]
        while self._running:
            try:
                if not self.state.is_fresh:
                    for name, url, parser in sources:
                        try:
                            req = urllib.request.Request(url, headers={"User-Agent": "PolyBot/1.0"})
                            resp = urllib.request.urlopen(req, timeout=5)
                            data = _json.loads(resp.read().decode())
                            price = parser(data)
                            if price > 0:
                                self.state.update(price, source=name.lower())
                                if self._on_price:
                                    self._on_price(price)
                                break
                        except Exception:
                            continue
            except Exception:
                pass
            time.sleep(2)

    def get_price(self) -> tuple:
        """Get current BTC price and freshness flag.

        Returns:
            (price, is_fresh) where is_fresh is True if data is < 5s old.
        """
        price, _ = self.state.get()
        return price, self.state.is_fresh

    def wait_for_price(self, timeout: float = 30) -> Optional[float]:
        """Block until a price is available, or timeout.

        Returns:
            BTC price as float, or None if timed out.
        """
        start = time.time()
        while time.time() - start < timeout:
            price, is_fresh = self.state.get()
            if price > 0:
                return price
            time.sleep(0.25)
        return None

    def test_connection(self) -> bool:
        """Test if we can get a BTC price from Binance (REST quick check).

        Returns:
            True if price retrieved successfully.
        """
        import urllib.request
        try:
            req = urllib.request.Request(
                BINANCE_REST_URL,
                headers={"User-Agent": "PolyBot/1.0"},
            )
            resp = urllib.request.urlopen(req, timeout=10)
            data = json.loads(resp.read().decode())
            price = float(data.get("price", 0))
            if price > 0:
                print(f"[price] Binance REST test OK: BTC = ${price:,.2f}")
                return True
            else:
                print("[price] Binance REST test: got zero price")
                return False
        except Exception as e:
            print(f"[price] Binance REST test FAILED: {e}")
            return False
