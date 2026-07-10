#!/usr/bin/env python3
"""Send Telegram message — runs without proxychains."""
import json, urllib.request, sys

msg = sys.argv[1] if len(sys.argv) > 1 else sys.stdin.read()
bot_token = sys.argv[2] if len(sys.argv) > 2 else ""
chat_id = sys.argv[3] if len(sys.argv) > 3 else ""

if not bot_token or not chat_id:
    print("Usage: telegram_send.py <message> <bot_token> <chat_id>")
    sys.exit(1)

url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
payload = json.dumps({"chat_id": chat_id, "text": msg, "parse_mode": "Markdown"}).encode("utf-8")
req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
urllib.request.urlopen(req, timeout=10)
print("Sent")
