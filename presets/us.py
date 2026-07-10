#!/usr/bin/env python3
"""Switch to US time preset (high volatility)."""
import os
env_path = "/opt/hermes_agent/polymarket_hermes_mantive_bot/.env"

with open(env_path) as f:
    lines = f.readlines()

new_lines = []
for line in lines:
    if line.startswith("MIN_BTC_DELTA="):
        new_lines.append("MIN_BTC_DELTA=0.05\n")
    else:
        new_lines.append(line)

with open(env_path, "w") as f:
    f.writelines(new_lines)

print("✅ US preset applied: MIN_BTC_DELTA=0.05%")
print("Restart bot for changes to take effect.")
