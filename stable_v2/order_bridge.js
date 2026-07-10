/**
 * Polymarket CLOB V2 order bridge
 * Rules:
 *  - FAK default (Fill-And-Kill — fills available, cancels rest)
 *  - postOnly must be false
 *  - BUY uses USDC dollar amount (bridge converts to shares)
 *  - SELL uses shares
 *  - Returns actual filled size — no fill = no trade
 */
const { ClobClient, OrderType, Side } = require("@polymarket/clob-client-v2");
const { createWalletClient, http } = require("viem");
const { polygon } = require("viem/chains");
const { privateKeyToAccount } = require("viem/accounts");

async function main() {
    let input = "";
    for await (const chunk of process.stdin) {
        input += chunk;
    }
    const params = JSON.parse(input);
    let { privateKey, funderAddress, tokenId, price, amount, side, action, useFok } = params;

    if (!privateKey.startsWith("0x")) privateKey = "0x" + privateKey;
    const account = privateKeyToAccount(privateKey);
    const walletClient = createWalletClient({
        account, chain: polygon, transport: http("https://polygon-rpc.com"),
    });

    try {
        const tempClient = new ClobClient({
            host: "https://clob.polymarket.com", chain: 137, signer: walletClient,
        });
        const creds = await tempClient.createOrDeriveApiKey();

        const client = new ClobClient({
            host: "https://clob.polymarket.com",
            chain: 137,
            signer: walletClient,
            creds,
            signatureType: 1,
            funderAddress: funderAddress,
        });

        if (action === "balance") {
            const bal = await client.getBalanceAllowance();
            const usdcBal = bal && (bal.balance !== undefined ? Number(bal.balance) : 0);
            console.log(JSON.stringify({ balance: usdcBal / 1e6 }));
            return;
        }

        if (action === "simplified_markets") {
            const sm = await client.getSimplifiedMarkets();
            console.log(JSON.stringify(sm));
            return;
        }

        if (action === "orderbook") {
            const book = await client.getOrderBook(tokenId);
            const bids = (book.bids || []).map(b => ({
                price: parseFloat(b.price), size: parseFloat(b.size),
            }));
            const asks = (book.asks || []).map(a => ({
                price: parseFloat(a.price), size: parseFloat(a.size),
            }));
            const bestBid = bids.length > 0 ? { price: bids[0].price, size: bids[0].size } : null;
            const bestAsk = asks.length > 0 ? { price: asks[0].price, size: asks[0].size } : null;
            const mid = bestBid && bestAsk ? (bestBid.price + bestAsk.price) / 2 : price;
            // Total depth within 2% of best ask (asks) or best bid (bids)
            const totalBidDepth = bids
                .filter(b => bestBid ? b.price >= bestBid.price * 0.98 : b.price >= mid * 0.99)
                .reduce((s, b) => s + b.price * b.size, 0);
            const totalAskDepth = asks
                .filter(a => bestAsk ? a.price <= bestAsk.price * 1.02 : a.price <= mid * 1.01)
                .reduce((s, a) => s + a.price * a.size, 0);
            console.log(JSON.stringify({
                bestBid, bestAsk, mid, spread: bestBid && bestAsk ? ((bestAsk.price - bestBid.price) / mid * 100).toFixed(3) + "%" : "N/A",
                totalBidDepth, totalAskDepth,
                bidLevels: bids.length, askLevels: asks.length,
            }));
            return;
        }

        if (action === "buy" || action === "sell") {
            const s = side.toUpperCase() === "BUY" ? Side.BUY : Side.SELL;
            const roundedPrice = Math.round(price * 100) / 100;

            // FAK — Fill-And-Kill via market order flow. postOnly must be false.
            console.error(JSON.stringify({
                _clob_payload: {
                    method: "createAndPostMarketOrder",
                    tokenID: tokenId.slice(0,16) + "...",
                    price: roundedPrice,
                    side: s,
                    amount: amount,          // USDC dollars for BUY
                    tickSize: "0.01",
                    negRisk: false,
                    orderType: "FAK",
                    postOnly: false,
                }
            }));
            const resp = await client.createAndPostMarketOrder(
                { tokenID: tokenId, amount: amount, side: s, price: roundedPrice },
                { tickSize: "0.01", negRisk: false },
                OrderType.FAK,
            );
            const outPrice = resp.price ? Math.round(parseFloat(resp.price) * 100) / 100 : price;
            const filled = parseFloat(resp.takingAmount) || parseFloat(resp.makingAmount) || 0;
            const filledSize = filled > 0 ? (filled / outPrice) : 0;
            console.log(JSON.stringify({
                success: resp.success || resp.status === "matched" || false,
                filled: filled > 0,
                filledSize, filledAmount: filled,
                price: outPrice, status: resp.status || "UNKNOWN",
                _clob_response: {
                    status: resp.status,
                    orderID: (resp.orderID || "").slice(0,20),
                    takingAmount: resp.takingAmount,
                    makingAmount: resp.makingAmount,
                    price: resp.price,
                    error: resp.error || "",
                },
                error: filled > 0 ? "" : "NO_FILL",
                orderID: resp.orderID || resp.id || "",
                txHash: (resp.transactionsHashes || [])[0] || "",
            }));
            return;
        }

        if (action === "cancel") {
            const orderID = params.orderID;
            if (!orderID) {
                console.log(JSON.stringify({ error: "Missing orderID" }));
                return;
            }
            await client.cancel_orders([orderID]);
            console.log(JSON.stringify({ success: true, cancelled: true }));
            return;
        }

        console.log(JSON.stringify({ error: "Unknown action: " + action }));
    } catch (err) {
        console.log(JSON.stringify({ success: false, error: err.message || String(err) }));
    }
}

main().catch(err => {
    console.log(JSON.stringify({ success: false, error: err.message }));
    process.exit(1);
});
