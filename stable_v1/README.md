# mantive_poly_bot - Stable V1

## Strategy
- Market: BTC 5-min UP/DOWN
- Min prob: 60%
- Min edge: 3%
- BTC delta filter: 0.003%
- Kelly fraction: 25%
- Bet range: $1–$2
- Safety factor: 1.00

## Order Execution
- Order type: FAK (Fill-And-Kill)
- Method: `createAndPostMarketOrder(..., OrderType.FAK)`
- postOnly: false
- BUY: USDC dollar amount
- SELL: shares
- BUY price: live best ask (capped at $0.99)
- Fill tracking: actual filled size/cost only

## Risk Limits
- Max daily loss: $25
- Max open positions: 1
- Max consecutive losses: 5 (halt)
- Max trades per market: 1
- Cooldown: 60s
- Max exposure per market: unlimited (controlled by Kelly)

## Safety Guards
- Duplicate-market guard (1 per 5-min window)
- Pre-trade validation (balance, amount, token_id)
- Kill switch (manual & automatic on max loss)
- Approval gate: disabled

## Architecture
```
bot.py          → Main loop, signal processing, trade execution
executor.py     → Order execution, bridge calls, pre-trade validation
order_bridge.js → Node.js CLOB V2 bridge (FAK market orders)
risk.py         → Risk limits, position tracking, kill switch
strategy.py     → Signal generation, probability model
market.py       → Market discovery, token ID resolution
telegram_notifier.py → Telegram alerts (queue-based)
telegram_daemon.py   → Queue processor with proxychains
price_feed.py   → BTC price feed (Binance WebSocket + REST)
```

## Files
- `.env` - Environment variables (filters, keys, config)
- `logs/trades.csv` - Trade history
