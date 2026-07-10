# PolyBot — Polymarket BTC 5-Minute Oracle Lag Scalper

An algorithmic trading bot that exploits the oracle lag between Binance
real-time BTC prices and Polymarket's 5-minute BTC UP/DOWN binary markets.

## How It Works

Every 5 minutes, Polymarket opens a binary market: "Will BTC be higher or
lower at the end of this 5-minute window?" Winning shares pay $1.00, losing
shares pay $0.00.

This bot watches BTC in real-time via Binance WebSocket. When BTC has moved
significantly but Polymarket's prices haven't fully caught up, the bot buys
the correct side at a discount and holds to resolution.

### The Strategy

**Brownian motion probability model** — Estimates the true probability BTC
finishes higher/lower based on current movement and time remaining.

**Three-layer entry filter:**
1. Model confidence ≥ 80%
2. Edge (true_prob − market_price) ≥ 5%
3. Margin of safety: only buy when price ≤ true_prob × 0.85

**Quarter-Kelly position sizing** — Conservative sizing at 25% of full Kelly,
$5–$25 per trade.

**Hold to resolution** — No stops. The edge comes from being right at the
end of the 5-minute window, not from timing exits.

## Quick Start

```bash
cd polymarket_bot

# Install dependencies
pip install -r requirements.txt

# Copy and configure environment
cp .env.example .env
# Edit .env with your Polymarket credentials

# Test connections
python bot.py --test-all

# Run paper trading (safe, no real money)
python bot.py --mode paper

# Run live trading (requires explicit confirmation)
python bot.py --mode live
```

## CLI Commands

| Command | Description |
|---------|-------------|
| `python bot.py --mode paper` | Paper trading (safe, default) |
| `python bot.py --mode live` | Live trading (requires confirmation) |
| `python bot.py --test-clob` | Test Polymarket CLOB connection |
| `python bot.py --test-binance` | Test Binance price feed |
| `python bot.py --test-all` | Run all diagnostics |

## Architecture

```
bot.py              → Main loop, window lifecycle, CLI entry
strategy.py         → Brownian motion model + Kelly sizing
market.py           → Polymarket market discovery (Gamma API)
price_feed.py       → Binance WebSocket for real-time BTC
executor.py         → Polymarket CLOB order execution
risk.py             → Risk management (limits, halts)
tracker.py          → CSV logging and analytics
telegram_notifier.py → Telegram alerts
```

## Configuration (.env)

### Required (for live trading)

| Variable | Description |
|----------|-------------|
| `POLY_PRIVATE_KEY` | Wallet private key (0x-prefixed) |
| `FUNDER_ADDRESS` | Polymarket proxy/safe address |
| `TRADE_MODE` | `paper` (default) or `live` |

### Strategy

| Variable | Default | Description |
|----------|---------|-------------|
| `MIN_EDGE` | `0.05` | Minimum edge (prob − price) |
| `MIN_PROB` | `0.80` | Minimum model probability |
| `SAFETY_FACTOR` | `0.85` | Only buy at price ≤ prob × this |
| `ENTRY_WINDOW_START` | `240` | Evaluate from T−240s |
| `ENTRY_WINDOW_END` | `10` | Stop evaluating at T−10s |
| `KELLY_FRACTION` | `0.25` | Quarter-Kelly |
| `MIN_BET` | `5.0` | Minimum notional |
| `MAX_BET` | `25.0` | Maximum per trade |
| `BANKROLL` | `100.0` | Starting bankroll |

### Risk Management

| Variable | Default | Description |
|----------|---------|-------------|
| `MAX_TRADE_SIZE` | `25.0` | Maximum USD per trade |
| `MAX_DAILY_LOSS` | `30.0` | Stop if session loss exceeds |
| `MAX_OPEN_POSITIONS` | `1` | Maximum concurrent positions |
| `MAX_CONSECUTIVE_LOSSES` | `5` | Halt after N losses in a row |
| `DAILY_LOSS_LIMIT` | `30.0` | Hard daily loss stop |

### Notifications

| Variable | Description |
|----------|-------------|
| `TELEGRAM_BOT_TOKEN` | From @BotFather |
| `TELEGRAM_CHAT_ID` | Your Telegram user ID |

## Safety Features

1. **Paper trading by default** — No real money is risked without explicit
   confirmation.

2. **Live trading confirmation** — Typing `yes` is required before any real
   orders are placed.

3. **Daily loss limit** — Trading halts if session P&L hits the configured
   limit (default: −$30).

4. **Consecutive loss halt** — Bot stops after 5 consecutive losing trades
   (configurable).

5. **CLOB circuit breaker** — Three consecutive API failures halt all
   trading with Telegram alert. Auto-recovers when API is healthy.

6. **Max trade size cap** — No single trade exceeds `MAX_TRADE_SIZE`.

## Logs

CSV logs are written to `logs/`:

- `signals.csv` — Every signal evaluated (traded or skipped)
- `trades.csv` — Full trade lifecycle with P&L
- `sessions.csv` — Session summaries

## VPS Deployment

```bash
# Clone and install
cd polymarket_bot
pip install -r requirements.txt
cp .env.example .env
# Edit .env with your keys

# Test first
python bot.py --test-all

# Paper trade to verify
python bot.py --mode paper

# Use screen/tmux for persistent sessions
tmux new -s polybot
python bot.py --mode live

# Detach: Ctrl+B, D
# Reattach: tmux attach -t polybot
```

## Dependencies

- Python 3.9+
- `py-clob-client` — Polymarket CLOB API
- `python-dotenv` — Environment configuration
- `websockets` — Binance WebSocket
- `httpx` — HTTP client (used by py-clob-client)
- `requests` — REST API fallback

## Risk Warning

**This bot trades real money on volatile 5-minute binary markets.** Each
trade is an all-or-nothing bet — shares pay $1 or $0. Even with an 80%
win rate, losing streaks are inevitable over hundreds of trades.

Start with paper trading. When going live, only use money you can afford
to lose entirely.

## License

MIT
