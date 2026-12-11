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

## Strategy Lab

Run the backend and the React app as usual, then open **Strategy Lab**. It works with
NIFTY 50, BHARTIARTL, or the NSE stock currently selected in the workspace. Pick
a history window and a cost assumption (basis points per side), and run a comparison.
An end date is optional; the default excludes today. No new package or token is required
beyond the app's existing server-side Upstox data token.

- **Hypotheses:** both setups use the previous available complete regular session's high
  or low, with the same directional structure on each side. The baseline needs a
  touch and close back through the level. SMC needs a sweep and reclaim, a strong close
  through the last already-confirmed two-bar swing (within six bars), and a retest that
  closes back through that swing (within another six bars). No future bars are used to
  confirm a swing at decision time. This is one operational definition of SMC, not every
  SMC variant. Conflicting signals and overlapping trades are skipped within each setup.
- **Data:** Upstox Historical Candle V3, five-minute OHLC. Partial or non-standard
  sessions are excluded, as is the first session after an observed partial day.
  Dates with no provider bars cannot be distinguished from holidays in this version.
  The previous reference must be no more than seven days earlier. Market context tags
  combine completed 15m closes with a change in earlier daily closes; tags are descriptive,
  not model filters. No raw market data is included in this source distribution.
- **Execution:** next bar open, at most one active trade per setup, fixed risk distance
  from the signal candle (baseline) or sweep extreme (SMC), same-day exit, stop-first
  if OHLC can't order both touches, next available bar open on a gap through the stop,
  no favorable price improvement on target gaps. R is net P&L divided by the initial
  stop distance. Costs are an all-in input deducted both ways, not an exact exchange fee
  model. Index points and theoretical shorts are not executable cash-index trades; this
  version does not backtest option contracts, guarantee fills, or place orders.
- **Validation:** use 30 prior complete sessions to pick 1.5R versus 2R targets, then test
  the next 15. The most recent 15 sessions are held out for a separate check. A
  validation leader needs at least 20 trades, positive after-cost expectancy, and
  positive net performance in a majority of validation folds. Confirm it only if
  the last holdout has at least five trades and positive net R. If it fails, don't search
  for a replacement on the holdout. Thresholds are screens, not statistical significance.
  Repeatedly changing rules after seeing the same holdout invalidates the comparison.
- **Replay:** pick either setup and a trade to inspect the prior level, sweep, shift,
  confirmation, entry and exit bars. Times are in IST; intrabar fills use candle
  assumptions rather than exchange tick reconstruction.
- **First version:** deterministic rules and a small parameter search. No trained AI
  or automated recommendations. Add a learned filter only if it beats its rules-only
  baseline out of sample. Use privately; do not expose the API or redistribute Upstox
  market data through a public dashboard.

[Upstox historical candle documentation](https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/)

**Cost audit:** the report shows gross R, trading costs in R, and net R for the
same fills. Open a trade to see its original stop distance and cost in price
units. Do not compare a 0-bps rerun to a costed run as if the trades were held
constant: changing costs can change the targets selected during training, which
can change the trade set. Editing the inputs clears the visible result until
you rerun the comparison.
