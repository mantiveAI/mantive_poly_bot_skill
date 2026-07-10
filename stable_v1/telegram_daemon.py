#!/usr/bin/env python3
"""Telegram sender daemon — runs WITHOUT proxychains. Reads from queue file."""
import json, os, time, sys

QUEUE_FILE = "/tmp/telegram_queue_poly.jsonl"
SENT_FILE = "/tmp/telegram_sent_poly.log"

bot_token = ""
chat_id = ""

def send(msg):
    import urllib.request
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = json.dumps({"chat_id": chat_id, "text": msg, "parse_mode": "Markdown"}).encode()
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=10)
    return True

# Load creds from env
from dotenv import load_dotenv
load_dotenv("/opt/hermes_agent/polymarket_hermes_mantive_bot/.env")
bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
chat_id = os.getenv("TELEGRAM_CHAT_ID", "")

if not bot_token or not chat_id:
    print("No Telegram credentials")
    sys.exit(1)

print(f"[telegram-daemon] Watching {QUEUE_FILE}")
while True:
    try:
        if os.path.exists(QUEUE_FILE):
            with open(QUEUE_FILE) as f:
                content = f.read()
            if content.strip():
                messages = content.split("---MSG_END---\n")
                for msg in messages:
                    msg = msg.strip()
                    if msg:
                        try:
                            send(msg)
                            time.sleep(0.5)
                        except Exception as e:
                            print(f"[telegram-daemon] Send failed: {e}")
                # Clear queue
                open(QUEUE_FILE, "w").close()
                with open(SENT_FILE, "a") as f:
                    f.write(f"{time.time()}: sent {len([m for m in messages if m.strip()])} messages\n")
        time.sleep(2)
    except KeyboardInterrupt:
        break
    except Exception as e:
        print(f"[telegram-daemon] Error: {e}")
        time.sleep(5)
