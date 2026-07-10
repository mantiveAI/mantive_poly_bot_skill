const { ClobClient, Side, OrderType } = require("@polymarket/clob-client");
const { privateKeyToAccount } = require("viem/accounts");

const pk = process.env.POLY_PK || "";
const tokenId = process.env.TOKEN_ID || "";

(async () => {
    try {
        const acc = privateKeyToAccount("0x" + pk);
        const signer = {
            account: acc, address: acc.address, getAddress: () => acc.address,
            _signTypedData: (d, t, v) => acc.signTypedData({ domain: d, types: t, primaryType: Object.keys(t).find(k => k !== "EIP712Domain") || "Order", message: v }),
        };
        const creds = await (new ClobClient("https://clob.polymarket.com", 137, signer)).createOrDeriveApiKey();
        const client = new ClobClient("https://clob.polymarket.com", 137, signer, creds, 0);
        const resp = await client.createAndPostMarketOrder(
            { tokenID: tokenId, amount: 1, side: Side.BUY },
            { tickSize: "0.01", negRisk: false }, OrderType.FOK);
        if (resp.error && resp.error.includes("invalid order version")) {
            console.log("STILL_BLOCKED");
            process.exit(1);
        }
        console.log("API_WORKS:" + JSON.stringify(resp));
        process.exit(0);
    } catch(e) {
        console.log("ERR:" + e.message);
        process.exit(1);
    }
})();
