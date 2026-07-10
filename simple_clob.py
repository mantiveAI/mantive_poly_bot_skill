"""
Minimal Polymarket CLOB client — avoids py-clob-client version issues.
Signs orders directly with eth-account and posts via HTTP.
"""
import json, time
import requests
from eth_account import Account
from eth_account.messages import encode_typed_data

CLOB_URL = "https://clob.polymarket.com"
CHAIN_ID = 137  # Polygon


class SimpleClobClient:
    """Minimal CLOB client for placing market orders."""

    def __init__(self, private_key: str, funder_address: str = ""):
        self.account = Account.from_key(private_key)
        self.address = self.account.address
        # Derive API credentials for L2 auth
        self.api_key, self.api_secret, self.api_passphrase = self._derive_api_creds()

    def _derive_api_creds(self):
        """Derive L2 API credentials from wallet."""
        from eth_account.messages import encode_defunct
        msg = "polymarket-api-key"
        signed = self.account.sign_message(encode_defunct(text=msg))
        api_key = signed.signature.hex()
        api_secret = "0x" + signed.signature.hex()[:64]
        api_passphrase = "0x" + signed.signature.hex()[64:128]
        return api_key, api_secret, api_passphrase

    def _sign_order(self, token_id: str, price: float, size: float, side: str, 
                     fee_rate_bps: int = 1000, nonce: int = 0, expiration: int = 0):
        """Sign an order following the Polymarket EIP-712 typed data format."""
        from eth_utils import to_checksum_address

        domain = {
            "name": "Polymarket CTF Exchange",
            "version": "1",
            "chainId": CHAIN_ID,
            "verifyingContract": "0x4D97DCd97eC945f40cF65F87097ACe5EA0476045",
        }
        message = {
            "salt": int(time.time() * 1000) % (2**63),
            "maker": to_checksum_address(self.address),
            "signer": to_checksum_address(self.address),
            "taker": "0x0000000000000000000000000000000000000000",
            "tokenId": token_id,
            "makerAmount": str(int(price * 1e6)),
            "takerAmount": str(int((1.0 - price) * 1e6)),
            "expiration": str(expiration),
            "nonce": str(nonce),
            "feeRateBps": str(fee_rate_bps),
            "side": 0 if side.upper() == "BUY" else 1,
        }

        eip712_types = {
            "EIP712Domain": [
                {"name": "name", "type": "string"},
                {"name": "version", "type": "string"},
                {"name": "chainId", "type": "uint256"},
                {"name": "verifyingContract", "type": "address"},
            ],
            "Order": [
                {"name": "salt", "type": "uint256"},
                {"name": "maker", "type": "address"},
                {"name": "signer", "type": "address"},
                {"name": "taker", "type": "address"},
                {"name": "tokenId", "type": "uint256"},
                {"name": "makerAmount", "type": "uint256"},
                {"name": "takerAmount", "type": "uint256"},
                {"name": "expiration", "type": "uint256"},
                {"name": "nonce", "type": "uint256"},
                {"name": "feeRateBps", "type": "uint256"},
                {"name": "side", "type": "uint8"},
            ],
        }

        encoded = encode_typed_data(full_message={
            "types": eip712_types,
            "domain": domain,
            "primaryType": "Order",
            "message": message,
        })
        signed = self.account.sign_message(encoded)
        signature = signed.signature.hex()

        return {
            "salt": str(message["salt"]),
            "maker": message["maker"],
            "signer": message["signer"],
            "taker": message["taker"],
            "tokenId": str(token_id),
            "makerAmount": message["makerAmount"],
            "takerAmount": message["takerAmount"],
            "expiration": str(expiration),
            "nonce": str(nonce),
            "feeRateBps": str(fee_rate_bps),
            "side": side.upper(),
            "signatureType": 0,  # EOA
            "signature": "0x" + signature,
        }

    def _build_l2_headers(self, method: str, path: str, body: str):
        """Build L2 authentication headers."""
        import hashlib, hmac
        from urllib.parse import urlparse

        timestamp = str(int(time.time()))
        parsed = urlparse(CLOB_URL)
        host = parsed.netloc

        # Create the prehash string
        prehash = timestamp + method.upper() + path + body
        signature = hmac.new(
            self.api_secret.encode() if isinstance(self.api_secret, str) else self.api_secret,
            prehash.encode(),
            hashlib.sha256
        ).hexdigest()

        return {
            "POLY_ADDRESS": self.address,
            "POLY_SIGNATURE": signature,
            "POLY_TIMESTAMP": timestamp,
            "POLY_API_KEY": self.api_key,
            "POLY_PASSPHRASE": self.api_passphrase,
            "Content-Type": "application/json",
        }

    def buy(self, token_id: str, amount_usd: float, price: float) -> dict:
        """Buy shares at the given price."""
        size = amount_usd
        order = self._sign_order(token_id, price, size, "BUY")
        body = json.dumps({
            "order": order,
            "owner": self.address,
            "orderType": "FOK",
        })
        headers = self._build_l2_headers("POST", "/order", body)
        resp = requests.post(f"{CLOB_URL}/order", data=body, headers=headers, timeout=15)
        if resp.status_code == 200:
            return resp.json()
        raise Exception(f"Order failed [{resp.status_code}]: {resp.text[:200]}")

    def sell(self, token_id: str, shares: float, price: float) -> dict:
        """Sell shares at the given price."""
        order = self._sign_order(token_id, price, shares, "SELL")
        body = json.dumps({
            "order": order,
            "owner": self.address,
            "orderType": "FOK",
        })
        headers = self._build_l2_headers("POST", "/order", body)
        resp = requests.post(f"{CLOB_URL}/order", data=body, headers=headers, timeout=15)
        if resp.status_code == 200:
            return resp.json()
        raise Exception(f"Order failed [{resp.status_code}]: {resp.text[:200]}")

    def get_balance(self) -> float:
        """Get USDC balance."""
        path = f"/balance-allowance?asset_type=COLLATERAL&signature_type=0"
        headers = self._build_l2_headers("GET", path, "")
        resp = requests.get(f"{CLOB_URL}{path}", headers=headers, timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            return float(data.get("balance", 0)) / 1e6
        return 0.0

    def get_price(self, token_id: str, side: str, amount: float) -> float:
        """Get market price for a token."""
        path = f"/price?token_id={token_id}&side={side.lower()}"
        headers = self._build_l2_headers("GET", path, "")
        resp = requests.get(f"{CLOB_URL}{path}", headers=headers, timeout=10)
        if resp.status_code == 200:
            return float(resp.json().get("price", 0))
        return 0.0
