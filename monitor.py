#!/usr/bin/env python3
"""Monitor script for Hermes Mantive Bot — reports trade activity."""
import os, sys, json, time

LOG_DIR = "/opt/hermes_agent/polymarket_hermes_mantive_bot/logs"
STATE_FILE = "/tmp/mantive_bot_last_check.json"

def get_last_trade():
    """Read the latest trade from signals.csv"""
    signals_path = os.path.join(LOG_DIR, "signals.csv")
    trades_path = os.path.join(LOG_DIR, "trades.csv")
    
    if not os.path.exists(signals_path):
        return None
    
    # Read last line of signals
    with open(signals_path) as f:
        lines = f.readlines()
    
    if len(lines) < 2:  # header only
        return None
    
    last = lines[-1].strip()
    return last


def main():
    # Get current balance
    sys.path.insert(0, '/opt/hermes_agent/polymarket_hermes_mantive_bot')
    from dotenv import load_dotenv
    load_dotenv('/opt/hermes_agent/polymarket_hermes_mantive_bot/.env')
    from executor import Executor
    
    pk = os.getenv('POLY_PRIVATE_KEY', '')
    fa = os.getenv('FUNDER_ADDRESS', '')
    
    executor = Executor(private_key=pk, funder_address=fa, dry_run=False)
    executor.initialize()
    balance = executor.get_balance()
    
    # Check for new trades
    last_trade = get_last_trade()
    
    # Load previous state
    prev = {}
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE) as f:
            prev = json.load(f)
    
    prev_balance = prev.get('balance', balance)
    prev_last_line = prev.get('last_signal', '')
    
    result = {
        'balance': balance,
        'balance_change': balance - prev_balance,
        'last_signal': last_trade or '',
    }
    
    # Report
    if balance != prev_balance or last_trade != prev_last_line:
        print(f"TRADE_ACTIVITY: balance=${balance:.2f} (change=${balance-prev_balance:+.2f})")
        if last_trade and last_trade != prev_last_line:
            print(f"SIGNAL: {last_trade}")
    else:
        print(f"NO_CHANGE: balance=${balance:.2f}, no new trades")
    
    # Save state
    with open(STATE_FILE, 'w') as f:
        json.dump(result, f)

if __name__ == '__main__':
    main()
