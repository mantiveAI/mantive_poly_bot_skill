#!/bin/bash
# Restart Polymarket live bot (cron-safe, skips interactive confirmation)
cd /opt/hermes_agent/polymarket_hermes_mantive_bot
export SKIP_CONFIRM=1
exec python3 bot.py --mode live
