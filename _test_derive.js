
const { ClobClient } = require("@polymarket/clob-client");
const { privateKeyToAccount } = require("viem/accounts");
(async () => {
    const acc = privateKeyToAccount("0x838e4dc37fe671ebea998f7fe4913b0a15bdc4985c85711d52c11bd8d8abc0c4");
    const signer = {
        account: acc, address: acc.address, getAddress: () => acc.address,
        _signTypedData: (d, t, v) => acc.signTypedData({ domain: d, types: t, primaryType: Object.keys(t).find(k => k !== "EIP712Domain") || "Order", message: v }),
    };
    const tc = new ClobClient("https://clob.polymarket.com", 137, signer);
    const origPost = tc.post.bind(tc);
    tc.post = async (url, config) => {
        console.log("URL:", url);
        console.log("CONFIG_KEYS:", Object.keys(config || {}));
        console.log("CONFIG_DATA:", typeof config?.data, config?.data ? JSON.stringify(config.data).substring(0, 300) : "null");
        return origPost(url, config);
    };
    const creds = await tc.createOrDeriveApiKey();
    console.log("CREDS_OK:", !!creds);
})();
