"""Market discovery for Polymarket 5-minute BTC Up/Down markets.

The market slug is deterministic: btc-updown-5m-{window_ts}
where window_ts = now - (now % 300), i.e. the start of the current 5-min window.
"""

import time
import json
import urllib.request
from dataclasses import dataclass
from typing import Optional

GAMMA_API = "https://gamma-api.polymarket.com"
PERIOD_SECONDS = {5: 300, 15: 900}


@dataclass
class MarketWindow:
    """Represents a single 5-minute BTC UP/DOWN market window."""

    slug: str
    condition_id: str
    token_id_up: str
    token_id_down: str
    window_start: int
    window_end: int
    opening_price: Optional[float] = None
    up_price: float = 0.50
    down_price: float = 0.50

    @property
    def seconds_remaining(self) -> float:
        return max(0, self.window_end - time.time())


# ── Window / slug utilities ──────────────────────────────────────


def current_window_ts(period_minutes: int = 5) -> int:
    """Calculate Unix timestamp for the start of the current window."""
    period = PERIOD_SECONDS[period_minutes]
    now = int(time.time())
    return now - (now % period)


def next_window_ts(period_minutes: int = 5) -> int:
    """Calculate when the next window opens."""
    period = PERIOD_SECONDS[period_minutes]
    return current_window_ts(period_minutes) + period


def market_slug(period_minutes: int = 5, window_ts: int = None) -> str:
    """Generate the deterministic market slug."""
    ts = window_ts or current_window_ts(period_minutes)
    return f"btc-updown-{period_minutes}m-{ts}"


# ── Gamma API helpers ─────────────────────────────────────────────


def fetch_market_by_slug(slug: str) -> Optional[dict]:
    """Fetch market data from Gamma API by slug."""
    try:
        url = f"{GAMMA_API}/events?slug={slug}"
        req = urllib.request.Request(url, headers={"User-Agent": "PolyBot/1.0"})
        resp = urllib.request.urlopen(req, timeout=10)
        data = json.loads(resp.read().decode())
        if data and len(data) > 0:
            return data[0]
        return None
    except Exception as e:
        print(f"[market] Failed to fetch {slug}: {e}")
        return None


def extract_token_ids(event_data: dict) -> tuple:
    """Extract UP and DOWN token IDs from Gamma event data.

    Polymarket BTC 5-min markets have a single market with:
      outcomes: ["Up", "Down"]
      clobTokenIds: ["<up_token>", "<down_token>"]  (JSON string)

    Returns:
        (token_id_up, token_id_down)
    """
    markets = event_data.get("markets", [])
    if len(markets) < 1:
        raise ValueError("No markets found in event data")

    market = markets[0]

    # clobTokenIds comes as a JSON string — parse it
    clob_tokens = market.get("clobTokenIds", [])
    if isinstance(clob_tokens, str):
        clob_tokens = json.loads(clob_tokens)

    if len(clob_tokens) < 2:
        raise ValueError(f"Expected 2 token IDs, got {len(clob_tokens)}")

    outcomes = market.get("outcomes", "")
    if isinstance(outcomes, str):
        outcomes = json.loads(outcomes)

    token_up = None
    token_down = None

    for i, outcome in enumerate(outcomes):
        if outcome.lower() == "up":
            token_up = clob_tokens[i]
        elif outcome.lower() == "down":
            token_down = clob_tokens[i]

    # Fallback: assume index 0 = Up, index 1 = Down
    if token_up is None:
        token_up = clob_tokens[0]
    if token_down is None:
        token_down = clob_tokens[1]

    return token_up, token_down


def get_current_market(period_minutes: int = 5) -> Optional[MarketWindow]:
    """Get the current active 5-min BTC market with all required info.

    Returns:
        MarketWindow if found, None otherwise.
    """
    wts = current_window_ts(period_minutes)
    slug = market_slug(period_minutes, wts)
    period = PERIOD_SECONDS[period_minutes]

    event = fetch_market_by_slug(slug)
    if not event:
        return None

    try:
        token_up, token_down = extract_token_ids(event)
    except ValueError as e:
        print(f"[market] {e}")
        return None

    condition_id = event.get("markets", [{}])[0].get("conditionId", "")

    # Parse outcome prices if available
    market_data = event.get("markets", [{}])[0]
    outcome_prices = market_data.get("outcomePrices", "")
    if isinstance(outcome_prices, str) and outcome_prices:
        outcome_prices = json.loads(outcome_prices)

    outcomes = market_data.get("outcomes", "")
    if isinstance(outcomes, str) and outcomes:
        outcomes = json.loads(outcomes)

    up_price = 0.50
    down_price = 0.50
    if isinstance(outcomes, list) and isinstance(outcome_prices, list):
        for i, outcome in enumerate(outcomes):
            if i < len(outcome_prices):
                if outcome.lower() == "up":
                    up_price = float(outcome_prices[i])
                elif outcome.lower() == "down":
                    down_price = float(outcome_prices[i])

    return MarketWindow(
        slug=slug,
        condition_id=condition_id,
        token_id_up=token_up,
        token_id_down=token_down,
        window_start=wts,
        window_end=wts + period,
        up_price=up_price,
        down_price=down_price,
    )


def test_market_discovery(period_minutes: int = 5) -> bool:
    """Test if we can discover the current BTC 5-min market.

    Returns:
        True if market found successfully.
    """
    print(f"[market] Testing market discovery for {period_minutes}-min BTC markets...")
    slug = market_slug(period_minutes)
    print(f"[market] Looking for slug: {slug}")

    event = fetch_market_by_slug(slug)
    if not event:
        print(f"[market] No market found for slug: {slug}")
        return False

    try:
        token_up, token_down = extract_token_ids(event)
        condition_id = event.get("markets", [{}])[0].get("conditionId", "")
        markets = event.get("markets", [{}])[0]
        outcome_prices = markets.get("outcomePrices", "[]")
        if isinstance(outcome_prices, str):
            outcome_prices = json.loads(outcome_prices)

        title = event.get("title", "Unknown")
        print(f"[market] Found market: {title}")
        print(f"[market]   Slug: {slug}")
        print(f"[market]   Condition ID: {condition_id}")
        print(f"[market]   UP token: {token_up}")
        print(f"[market]   DOWN token: {token_down}")
        print(f"[market]   Prices: UP={outcome_prices[0] if len(outcome_prices) > 0 else '?'} "
              f"DOWN={outcome_prices[1] if len(outcome_prices) > 1 else '?'}")
        return True

    except Exception as e:
        print(f"[market] Market discovery failed: {e}")
        return False
