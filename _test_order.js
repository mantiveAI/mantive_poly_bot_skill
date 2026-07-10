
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
    
    // Intercept raw fetch
    const origFetch = global.fetch;
    global.fetch = async (url, init) => {
        console.log("FETCH_URL:", url);
        console.log("FETCH_HEADERS:", JSON.stringify(Object.fromEntries(init.headers?.entries?.() || [])));
        const body = typeof init.body === 'string' ? init.body : init.body;
        console.log("FETCH_BODY:", body?.substring?.(0, 600) || String(body).substring(0, 600));
        const resp = await origFetch(url, init);
        const text = await resp.clone().text();
        console.log("FETCH_STATUS:", resp.status);
        console.log("FETCH_RESP:", text.substring(0, 300));
        return resp;
    };
    
    await client.createAndPostMarketOrder(
        { tokenID: "75977196822790501009852506947918470932768736054443196777558845647775611641044", amount: 1, side: Side.BUY },
        { tickSize: "0.01", negRisk: false }, OrderType.FOK);
})();
