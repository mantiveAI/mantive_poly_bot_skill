# PolyBot — Polymarket BTC 5-Minute BTC Oracle Trading Bot

A production-ready algorithmic trading bot for Polymarket BTC 5-minute UP/DOWN markets.

PolyBot monitors real-time BTC prices, evaluates every 5-minute market using a probability model, executes FAK (Fill-And-Kill) orders through the Polymarket CLOB V2 API, and automatically manages risk, bankroll, reconciliation, and Telegram reporting.

---

# Features

* BTC 5-minute UP/DOWN trading
* Binance real-time price feed
* Brownian Motion probability model
* Edge-based entry filtering
* Quarter Kelly position sizing (25%)
* Full-window scanning (T-240s → T-10s)
* Fill-And-Kill (FAK) execution
* Automatic settlement tracking
* Balance reconciliation
* Duplicate-order protection
* Telegram reporting
* Paper Trading & Live Trading modes
* Production-ready POLY_PROXY authentication

---

# Trading Strategy

The bot evaluates every BTC 5-minute market independently.

A trade is executed only when all configured conditions are satisfied.

Current production strategy:

* Minimum Probability: **60%**
* Minimum Edge: **3%**
* Kelly Fraction: **25%**
* Entry Window: **T-240s → T-10s**
* Order Type: **FAK (Fill-And-Kill)**
* Full-window scanning enabled
* Maximum one trade per market
* Maximum one open position

The strategy holds positions until market resolution.

There are **no stop losses or take profits**.

---

# Authentication

Production authentication uses the **POLY_PROXY** architecture.

| Component       | Production                       |
| --------------- | -------------------------------- |
| Wallet          | Magic Wallet                     |
| Signature Type  | `1` (POLY_PROXY)                 |
| Signer          | Magic Wallet EOA                 |
| Funder          | POLY_PROXY Address               |
| Maker           | POLY_PROXY                       |
| API Credentials | Derived from Magic Wallet signer |
| CLOB Client     | py-clob-client-v2                |

The production bot does **not** use POLY_1271 (`signature_type=3`).

---

# Project Structure

```
bot.py
│
├── strategy.py
├── market.py
├── price_feed.py
├── executor.py
├── risk.py
├── tracker.py
├── telegram_notifier.py
├── order_bridge.js
└── logs/
```

---

# Quick Start

```bash
git clone <repository>

cd polymarket_bot

pip install -r requirements.txt

cp .env.example .env
```

Configure `.env`, then test everything:

```bash
python bot.py --test-all
```

Paper Trading:

```bash
python bot.py --mode paper
```

Live Trading:

```bash
python bot.py --mode live
```

---

# CLI

| Command                        | Description          |
| ------------------------------ | -------------------- |
| `python bot.py --mode paper`   | Paper Trading        |
| `python bot.py --mode live`    | Live Trading         |
| `python bot.py --test-all`     | Run full diagnostics |
| `python bot.py --test-clob`    | Test Polymarket CLOB |
| `python bot.py --test-binance` | Test Binance feed    |

---

# Environment Variables

## Authentication

| Variable           | Description              |
| ------------------ | ------------------------ |
| `POLY_PRIVATE_KEY` | Magic Wallet private key |
| `FUNDER_ADDRESS`   | POLY_PROXY address       |
| `POLY_API_KEY`     | Derived API key          |
| `POLY_SECRET`      | Derived API secret       |
| `POLY_PASSPHRASE`  | Derived API passphrase   |
| `CHAIN_ID`         | Polygon (`137`)          |
| `SIGNATURE_TYPE`   | `1`                      |

---

## Trading

| Variable             | Value   |
| -------------------- | ------- |
| `MIN_PROB`           | `0.60`  |
| `MIN_EDGE`           | `0.03`  |
| `KELLY_FRACTION`     | `0.25`  |
| `ENTRY_WINDOW_START` | `240`   |
| `ENTRY_WINDOW_END`   | `10`    |
| `ORDER_TYPE`         | `FAK`   |
| `POST_ONLY`          | `false` |

---

## Risk Management

| Variable                | Value        |
| ----------------------- | ------------ |
| `MAX_OPEN_POSITION`     | `1`          |
| `MAX_TRADES_PER_MARKET` | `1`          |
| `MAX_DAILY_LOSS`        | Configurable |
| `COOLDOWN_SECONDS`      | `0`          |

---

## Telegram

| Variable             | Description        |
| -------------------- | ------------------ |
| `TELEGRAM_BOT_TOKEN` | Telegram Bot Token |
| `TELEGRAM_CHAT_ID`   | Telegram Chat ID   |

---

# Safety Features

* One trade per market
* One open position
* Duplicate-order protection
* Full reconciliation
* Balance synchronization
* Unknown submission handling
* Automatic settlement tracking
* Telegram notifications
* Non-blocking notification queue
* Runtime authentication validation
* No secret leakage to logs
* Production authentication lock
* Paper Trading mode

---

# Runtime Flow

```
Binance WebSocket
        │
        ▼
Probability Model
        │
        ▼
Signal Filters
        │
        ▼
Risk Guard
        │
        ▼
Position Sizing
        │
        ▼
Executor
        │
        ▼
order_bridge.js
        │
        ▼
Polymarket CLOB V2
        │
        ▼
Settlement
        │
        ▼
Balance Reconciliation
        │
        ▼
Telegram Report
```

---

# Logging

Logs are stored under:

```
logs/
```

Generated files include:

* `signals.csv`
* `trades.csv`
* `sessions.csv`

---

# VPS Deployment

```bash
git clone <repository>

cd polymarket_bot

pip install -r requirements.txt

cp .env.example .env

python bot.py --test-all

python bot.py --mode paper

tmux new -s polybot

python bot.py --mode live
```

Detach:

```
Ctrl+B
D
```

Reconnect:

```bash
tmux attach -t polybot
```

---

# Dependencies

* Python 3.10+
* py-clob-client-v2
* websockets
* requests
* httpx
* python-dotenv

---

# Risk Warning

This software trades real money on highly volatile binary prediction markets.

Past performance does not guarantee future results.

Always begin with paper trading or a small bankroll, validate authentication and execution, and only trade funds you can afford to lose.

---

# License

MIT
