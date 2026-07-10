
const { ClobClient, Side, OrderType } = require("@polymarket/clob-client");
const { privateKeyToAccount } = require("viem/accounts");
(async () => {
    const acc = privateKeyToAccount("0x838e4dc37fe671ebea998f7fe4913b0a15bdc4985c85711d52c11bd8d8abc0c4");
    const signer = {
        account: acc, address: acc.address, getAddress: () => acc.address,
        _signTypedData: (d, t, v) => acc.signTypedData({ domain: d, types: t, primaryType: Object.keys(t).find(k => k !== "EIP712Domain") || "Order", message: v }),
    };
    const creds = await (new ClobClient("https://clob.polymarket.com", 137, signer)).createOrDeriveApiKey();
    const client = new ClobClient("https://clob.polymarket.com", 137, signer, creds, 0);
    const resp = await client.createAndPostMarketOrder(
        { tokenID: "26079816535979367248106582455207530314820514614747100230892585116827144059301", amount: 1, side: Side.BUY },
        { tickSize: "0.01", negRisk: false }, OrderType.FOK);
    console.log("VIA_TOR:" + JSON.stringify(resp));
})().catch(e => console.log("VIA_TOR_ERR:" + e.message));
