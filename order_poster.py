"""
Order poster — uses py-clob-client for signing, raw HTTP for posting.
Bypasses post_order() which has version incompatibility.
"""
import json
import requests
from py_clob_client.signing.hmac import build_hmac_signature
from py_clob_client.utilities import order_to_json
from py_clob_client.headers.headers import POLY_ADDRESS, POLY_SIGNATURE, POLY_TIMESTAMP, POLY_API_KEY, POLY_PASSPHRASE

CLOB_URL = "https://clob.polymarket.com"


def post_signed_order(client, signed_order, order_type="FOK") -> dict:
    """Post a SignedOrder to the CLOB using raw HTTP + py-clob-client's HMAC signing."""
    import time

    address = client.get_address()
    creds = client.create_or_derive_api_creds()

    body_data = order_to_json(signed_order, address, order_type)
    body = json.dumps(body_data, separators=(",", ":"))

    timestamp = int(time.time())
    path = "/order"

    hmac_sig = build_hmac_signature(
        creds.api_secret, timestamp, "POST", path, body
    )

    headers = {
        POLY_ADDRESS: address,
        POLY_SIGNATURE: hmac_sig,
        POLY_TIMESTAMP: str(timestamp),
        POLY_API_KEY: creds.api_key,
        POLY_PASSPHRASE: creds.api_passphrase,
        "Content-Type": "application/json",
    }

    resp = requests.post(f"{CLOB_URL}{path}", data=body, headers=headers, timeout=15)
    if resp.status_code in (200, 201):
        return resp.json()
    raise Exception(f"Order POST failed [{resp.status_code}]: {resp.text[:300]}")
