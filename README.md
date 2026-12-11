# Axeiro Algo

A research and paper-trading dashboard for NSE-listed stocks, stock options and NIFTY 50 index options. It never sends orders to a broker and does not generate buy/sell recommendations.

## Local setup

Run the FastAPI API and Vite UI in separate terminals. Use Python 3.12 and a Node release supported by Vite 8 (Node 22.12+ on the 22.x line, or Node 24).

1. In `server/`, create a virtual environment (`python -m venv .venv`) and activate it. In Windows PowerShell, use `.\.venv\Scripts\Activate.ps1`.
2. Run `python -m pip install -r requirements.txt`.
3. Copy `server/.env.example` to `server/.env` and configure `UPSTOX_ACCESS_TOKEN` (Upstox documents a free [read-only Analytics Token](https://upstox.com/developer/api-documentation/analytics-token/) for these market-data APIs). Keep the token server-side; never put it in a frontend variable or commit it.
4. Still in `server/`, run `python -m uvicorn src.main:app --reload --port 9000`. API docs: `http://127.0.0.1:9000/docs`.
5. In `app/`, run `npm ci`, then `npm run dev`. Open the URL Vite prints. Vite proxies `/api` to the local FastAPI server. For deployment, serve `app/dist` and proxy `/api` to FastAPI on the same origin; disable proxy buffering for `/api/stream/options` and allow streaming timeouts.

## What the dashboard shows

- **Technical analysis:** Switch between 5-minute, 15-minute, and daily NSE candles from Upstox. Upstox candle snapshots refresh every 20 seconds while visible; the chart is not reconstructed from each streamed trade. Indicators and swing support/resistance use only closed candles. A possible pattern on an open bar is provisional; a solid chart marker means a pattern matched a closed bar, not a forecast. Check the chart date and the provider's handling of splits and other corporate actions before comparing levels with another platform.
- **Market context:** Nifty 50 uses completed 5-minute candles for its session trend, India VIX measures expected volatility, and the S&P 500, DAX and Nikkei 225 give a simple directional breadth reading. Global prices may be delayed or show the prior session; the app shows timestamps and provider delay, and excludes stale readings from breadth. This is price-based market tone, not headline sentiment.
- **Relevant news:** Recent headlines from Upstox and source links matching the selected company. Coverage depends on the news provider and is not a substitute for checking official exchange filings.
- **Opening option premiums:** NSE's regular derivatives pre-open auction applies to eligible futures, not options. Any premium shown before the normal session is a model estimate, not an exchange quote or a fill price. The model starts from the previous underlying close, or a hypothetical underlying price you enter. It infers volatility from each contract’s previous close and shows a range for underlying prices ±1% from the reference. The range is not a confidence interval. The dashboard does not fetch a live pre-open indicative price. The first actual option trade for the same contract establishes the session open. An estimate is not a guarantee of executable price, particularly if the spread is wide or no fresh trade exists.

References: [NSE pre-open rules](https://www.nseindia.com/static/products-services/equity-derivatives-pre-open-session), [Upstox API](https://upstox.com/developer/api-documentation/), [Upstox instrument news](https://upstox.com/developer/api-documentation/get-news/).

## Paper trading

1. Search for an NSE stock that has options, or open **Indices → NIFTY 50**. Choose an expiry and a CE or PE contract in **Opening option premiums**.
2. During the regular NSE derivatives session, check the option’s **LTP** (last traded price), bid, and ask. The option chain, underlying stock LTP or index level, and open-position marks use events from Upstox Market Data Feed V3 (WebSocket server-side; SSE to the browser). The display follows broker events, not a guaranteed capture of every exchange trade. Old trade prices or disconnected quotes are hidden. The paper ticket separately checks a fresh REST quote before execution. The pre-open model estimate is never used for a fill.
3. Enter whole lots and submit a paper buy. A paper buy uses the best available ask; closing an existing long position uses the best available bid. The server fetches a fresh quote at submission and rejects the order if the market or quote is unavailable, the quoted size is insufficient, or the paper account cannot afford it.
4. Use the paper portfolio to see virtual buying power, open positions, P&L and trade history. The starter balance is ₹1,00,000 in virtual INR. No broker account funds are used. Unrealized P&L is marked to the last traded price only while a fresh same-session quote is available; your simulated exit still uses the bid.

The local, single-user ledger is saved to `server/data/paper.sqlite3` (override via the `AXEIRO_PAPER_DB` environment variable). Back up that file if you want to retain practice history. It does not support short selling, queue priority, fees, or automatic settlement at expiry. On regular NSE sessions, an expiring index option stops trading at 15:30 IST while later expiries follow the derivatives market session. The app enforces the contract cutoff separately from the session. Close positions manually before expiry; any remaining lots stay visible as unsettled, and no estimated payout is credited. A displayed quote or simulated fill is not a guarantee of a fill in the market.

Market data sources: [Upstox Market Data Feed V3](https://upstox.com/developer/api-documentation/v3/get-market-data-feed/), [Upstox Full Market Quotes](https://upstox.com/developer/api-documentation/get-full-market-quote-v3/).

## If prices are missing

- Check the feed status during the regular NSE derivatives session. Thinly traded contracts can have a bid/ask update without a recent last trade. It is normal for some prices to be blank.
- If the market stream cannot connect, check local credentials, broker feed access and whether the two-stream limit has been reached. Close unused tabs. The app does not silently replace the stream with polling.
- On Windows, install all server requirements with the same Python that runs Uvicorn. If the startup log says `ZoneInfoNotFoundError: Asia/Kolkata`, reinstall dependencies or install `tzdata` in that Python environment.

## Checks

- API: from `server/`, run `python -m unittest discover -s tests -v`.
- UI: from `app/`, run `npm run lint` and `npm run build`.

This repository is intended for local research. Before hosting it for other people, add access controls and confirm that the provider licenses allow your intended use and redistribution.

### Index-specific data
- NIFTY 50 is the first supported index. Its 5m, 15m and daily chart is for the underlying index in points; option premiums and fills are displayed in rupees per unit. The index is calculated, not traded, so company news and volume ratios are not shown in the index workspace.
- The index chain uses the exact Upstox instrument key and matches both contract and chain responses for strike, expiry and side. The execution ticket verifies the tradable lot size independently from Upstox’s instrument catalogue.
- See [NSE closing session rules](https://www.nseindia.com/static/products-services/closing-auction-session), [Upstox option contracts](https://upstox.com/developer/api-documentation/get-option-contracts/) and [Upstox market feed](https://upstox.com/developer/api-documentation/v3/get-market-data-feed/).

## Support / resistance watchlist and backtest

The built-in watchlist starts with **BHARTIARTL, ITC, M&M, RELIANCE, ICICIBANK**.
Use stock search, remove a row, and click **Add selected stock** to replace it.
The five-stock scanner runs inside the local Python server. The server records
events in `server/data/watch.sqlite3` (override with `AXEIRO_WATCH_DB`). Keep this
file along with `.env` and the paper ledger when upgrading. Run one Uvicorn
worker and keep the dashboard private, just like the paper wallet.

**One rule in live and historical modes:**
1. Know the level before the candidate candle opens. The detector uses the
   previous regular-session high/low and 15-minute swings that already have
   two completed candles on their right. A level touch is allowed within a
   0.10% zone; a wick more than 0.20% through the level is not considered a
   rejection by this rule.
2. A closed bullish 5-minute rejection at support (bearish at resistance)
   starts a setup. This is the only event that sends a desktop notification.
3. A later 5-minute close through the rejection candle's high/low within
   three bars confirms the setup. A break of the opposite extreme first
   invalidates it. The log records the outcome. Confirmation is not a trade
   recommendation. Repeats are suppressed while pending and for six bars
   between building alerts in the same direction.
4. The backtest simulates next-open entries, with a 1.5R target, stop at the
   rejection extreme, and no overnight positions. It skips opening gaps that
   chase the entry by more than half the confirmation-to-stop distance. It
   uses unfavorable gap stops and stop-first if OHLC can't resolve which
   level was hit first. Gross and net results use identical trades, with costs
   deducted both sides. Rules are fixed across earlier and latest-15-session
   samples. This is an underlying-price simulation, not CE/PE P&L.

Set the existing Upstox token on the server. The scanner verifies cash session
timing and checks closed 5-minute candles every 25 seconds, not every market tick.
It does not bridge missing bars, treat old setups as fresh alerts, or place real
orders. Partial/nonstandard regular sessions are excluded from replay, and absent
dates cannot always be distinguished from holidays by historical bars alone.

Click **Enable desktop alerts** and allow notifications in your browser (localhost
or HTTPS). Leave the tab and Python server running while working elsewhere;
with the tab closed the server can still log events, but cannot show desktop
notifications. If the Windows machine sleeps or the server stops, monitoring
stops. Allow site notifications in Windows/browser settings and check the feed
status; an empty log isn't proof that quotes were available. Use privately;
do not expose local APIs or redistribute Upstox market data.

[Upstox intraday candle documentation](https://upstox.com/developer/api-documentation/v3/get-intra-day-candle-data/)
