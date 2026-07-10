#!/usr/bin/env python3
"""Check if Polymarket CLOB is accepting orders. Exit 0 if yes, 1 if no."""
import os, sys, json, subprocess

sys.path.insert(0, '/opt/hermes_agent/polymarket_hermes_mantive_bot')
from dotenv import load_dotenv
load_dotenv('/opt/hermes_agent/polymarket_hermes_mantive_bot/.env')
from market import get_current_market

pk = os.getenv('POLY_PRIVATE_KEY', '')
market = get_current_market(5)

js = f'''
const {{ ClobClient, Side, OrderType, Chain }} = require("@polymarket/clob-client-v2");
const {{ privateKeyToAccount }} = require("viem/accounts");
(async () => {{
    const acc = privateKeyToAccount("0x{pk}");
    const signer = {{
        account: acc, address: acc.address, getAddress: () => acc.address,
        _signTypedData: (d, t, v) => acc.signTypedData({{ domain: d, types: t, primaryType: Object.keys(t).find(k => k !== "EIP712Domain") || "Order", message: v }}),
    }};
    const creds = await (new ClobClient({{ host: "https://clob.polymarket.com", chain: Chain.POLYGON, signer }})).createOrDeriveApiKey();
    const client = new ClobClient({{ host: "https://clob.polymarket.com", chain: Chain.POLYGON, signer, creds, signatureType: 0 }});
    const resp = await client.createAndPostMarketOrder(
        {{ tokenID: "{market.token_id_down}", amount: 1, side: Side.BUY }},
        {{ tickSize: "0.01", negRisk: false }}, OrderType.FOK);
    if (resp.error && resp.error.includes("invalid order version")) {{
        console.log("STILL_BLOCKED");
        process.exit(1);
    }}
    console.log("API_WORKS:" + JSON.stringify(resp));
    process.exit(0);
}})().catch(e => {{
    console.log("ERR:" + e.message);
    process.exit(1);
}});
'''

r = subprocess.run(['node', '-e', js], capture_output=True, text=True, timeout=25,
                   cwd='/opt/hermes_agent/polymarket_hermes_mantive_bot')
print(r.stdout.strip() or 'ERR: ' + r.stderr.strip())
sys.exit(r.returncode)
