#!/usr/bin/env python3
"""Switch to Asian time preset (low volatility)."""
import os, sys
env_path = "/opt/hermes_agent/polymarket_hermes_mantive_bot/.env"

# Read current env
with open(env_path) as f:
    lines = f.readlines()

# Update MIN_BTC_DELTA
new_lines = []
for line in lines:
    if line.startswith("MIN_BTC_DELTA="):
        new_lines.append("MIN_BTC_DELTA=0.01\n")
    else:
        new_lines.append(line)

with open(env_path, "w") as f:
    f.writelines(new_lines)

print("✅ Asian preset applied: MIN_BTC_DELTA=0.01%")
print("Restart bot for changes to take effect.")
