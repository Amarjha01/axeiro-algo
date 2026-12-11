import asyncio
from datetime import date, datetime, time, timedelta
from time import monotonic
from urllib.parse import quote
from zoneinfo import ZoneInfo

from src.features.market.analytics import daily_candles, implied_volatility, option_value, positive
from src.features.market.instruments import INDEX_KEYS, index_expiry_cutoff, option_underlying
from src.features.market.technical import technical_payload
from src.features.market.upstox import MarketDataError, UpstoxClient

IST = ZoneInfo("Asia/Kolkata")
RATE = 0.06
SPOT_MOVE = 0.01
SOURCE = "Upstox / NSE"
MODEL = {
    "name": "Black–Scholes",
    "spot_move_pct": SPOT_MOVE * 100,
    "risk_free_rate_pct": RATE * 100,
    "notes": "Volatility inferred from previous closes. No dividends assumed. Range varies underlying spot by ±1%; not a confidence interval or executable quote.",
}


def timestamp(value):
    try:
        if isinstance(value, (int, float)) or str(value).isdigit():
            return datetime.fromtimestamp(float(value) / 1000, tz=IST)
        raw = datetime.fromisoformat(value)
        return raw.astimezone(IST) if raw.tzinfo else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def object_rows(payload):
    data = payload.get("data")
    if not isinstance(data, list):
        raise MarketDataError("unavailable", "Upstox returned an invalid market-data list.")
    return [item for item in data if isinstance(item, dict)]


def quotes_by_key(payload):
    data = payload.get("data", {})
    if not isinstance(data, dict):
        return {}
    return {row["instrument_token"]: row for row in data.values() if isinstance(row, dict) and isinstance(row.get("instrument_token"), str)}


def years_between(end, start):
    return (end - start).total_seconds() / (365 * 24 * 60 * 60)


def safe_actual(quote_row, opens, closes, now):
    ohlc = quote_row.get("ohlc")
    if not isinstance(ohlc, dict):
        return None
    candle_time = timestamp(ohlc.get("ts"))
    traded_at = timestamp(quote_row.get("last_trade_time"))
    if (
        candle_time and candle_time.date() == opens.date()
        and traded_at and opens <= traded_at <= min(now, closes)
        and positive(quote_row.get("volume"))
    ):
        return positive(ohlc.get("open"))
    return None


class MarketService:
    def __init__(self):
        self.upstox = UpstoxClient()
        self.catalogue = None
        self.option_catalogue = {}
        self.option_session_cache = None
        self.catalogue_expires = 0.0
        self.catalogue_lock = asyncio.Lock()

    async def get_ltp(self, instrument_key: str):
        return await self.upstox.get("/v3/market-quote/ltp", params={"instrument_key": instrument_key})

    async def _load_catalogue(self):
        async with self.catalogue_lock:
            if self.catalogue is None or monotonic() >= self.catalogue_expires:
                rows = await self.upstox.instruments()
                self.catalogue = [
                    {"symbol": row["trading_symbol"], "name": row["name"], "instrument_key": row["instrument_key"]}
                    for row in rows
                    if isinstance(row, dict) and row.get("segment") == "NSE_EQ" and row.get("instrument_type") == "EQ"
                    and all(isinstance(row.get(field), str) and row[field] for field in ("trading_symbol", "name", "instrument_key"))
                ]
                self.option_catalogue = {
                    row['instrument_key']: row for row in rows
                    if isinstance(row, dict) and row.get('segment') == 'NSE_FO'
                    and row.get('instrument_type') in ('CE', 'PE')
                    and option_underlying(row)
                    and isinstance(row.get('instrument_key'), str)
                }
                self.catalogue_expires = monotonic() + 60 * 60

    async def option_quotes(self, instrument_keys: list[str], now=None):
        from src.features.market.option_quotes import read_option_quotes

        return await read_option_quotes(self, instrument_keys, now)

    async def stocks(self, query):
        await self._load_catalogue()
        needle = query.strip().casefold()
        results = [
            row for row in self.catalogue
            if needle in row["symbol"].casefold() or all(word in row["name"].casefold() for word in needle.split())
        ]
        results.sort(key=lambda row: (row["symbol"].casefold() != needle, not row["symbol"].casefold().startswith(needle), row["symbol"]))
        return {"status": "ok" if results else "no_data", "stocks": results[:20]}

    async def candles(self, key, today, lookback):
        from_date, to_date = today - timedelta(days=lookback), today - timedelta(days=1)
        res = await self.upstox.get(f"/v3/historical-candle/{quote(key, safe='')}/days/1/{to_date}/{from_date}")
        data = res.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("candles"), list):
            raise MarketDataError("unavailable", "Upstox returned an invalid candle response.")
        return daily_candles(data["candles"], today)

    async def technical(self, key, interval='1d'):
        return await technical_payload(self, key, interval, datetime.now(IST))

    async def _full_quotes(self, instrument_keys):
        res = await self.upstox.get("/v3/market-quote/quotes", {"instrument_key": ",".join(instrument_keys)})
        return quotes_by_key(res)

    async def options(self, key, expiry: date | None, indicative_spot: float | None = None, now=None):
        now = (now or datetime.now(IST)).astimezone(IST)
        today = now.date()
        res = await self.upstox.get("/v2/option/contract", {"instrument_key": key})
        listed = object_rows(res)
        expiries = sorted({
            row["expiry"] for row in listed
            if isinstance(row.get("expiry"), str) and row["expiry"] >= today.isoformat()
        })
        shell = {"as_of": now.isoformat(), "session_date": today.isoformat(), "source": SOURCE,
                 "expiry": None, "expiries": expiries, "underlying_reference": None, "contracts": [], "model": MODEL}
        if not expiries:
            return {**shell, "status": "no_options", "message": "Upstox lists no active NSE option contracts for this underlying."}
        today_cutoff = index_expiry_cutoff(key, today, IST)
        default_expiry = next((day for day in expiries if day > today.isoformat()), expiries[0]) if today_cutoff and now >= today_cutoff else expiries[0]
        selected = expiry.isoformat() if expiry else default_expiry
        shell["expiry"] = selected
        if selected not in expiries:
            return {**shell, "status": "invalid_expiry", "message": "Select an available expiry for this underlying."}
        timings = await self.upstox.get(f"/v2/market/timings/{today}")
        windows = [
            (timestamp(row.get("start_time")), timestamp(row.get("end_time")))
            for row in object_rows(timings) if row.get("exchange") in ("NFO", "NSE_FO")
        ]
        windows = [(s, e) for s, e in windows if s and e and s.date() == today and s < e]
        if not windows:
            return {**shell, "status": "market_closed", "message": "Upstox reports no NSE derivatives session for today."}
        # A derivatives timings payload might include the futures-only pre-open.
        # Do not label any option trade before the 09:15 IST normal opening as actual.
        opens = max(min(s for s, _ in windows), datetime.combine(today, time(9, 15), IST))
        closes = max(e for _, e in windows)
        expiry_day = date.fromisoformat(selected)
        index_cutoff = index_expiry_cutoff(key, expiry_day, IST)
        if index_cutoff and expiry_day == today:
            closes = min(closes, index_cutoff)
            shell["expiry_cutoff_at"] = closes.isoformat()
        if closes <= opens:
            return {**shell, "status": "unavailable", "message": "Could not identify today's regular option session."}
        preopen = now < opens
        chain_res, equity = await asyncio.gather(
            self.upstox.get("/v2/option/chain", {"instrument_key": key, "expiry_date": selected}),
            self._full_quotes([key]),
        )
        chain = [row for row in object_rows(chain_res) if row.get("underlying_key") == key and row.get("expiry") == selected and positive(row.get("strike_price"))]
        stock = equity.get(key, {})
        # Prior close remains explicitly labeled; dated from the completed cash candle.
        previous = (await self.candles(key, today, 20)) if preopen else []
        prior_candle = previous[-1] if previous else None
        prev_spot = positive(stock.get("prev_close_price")) or (prior_candle["close"] if prior_candle else None)
        ref_spot, ref_kind = prev_spot, "previous_close"
        ref_as_of = prior_candle["date"] if prior_candle else None
        # REST equilibrium fields are documented for the closing auction.
        # Never reuse them as a current pre-open price. A manually entered value
        # is an explicitly hypothetical underlying scenario.
        if preopen and indicative_spot is not None:
            ref_spot, ref_kind, ref_as_of = indicative_spot, "user_scenario", now.isoformat()
        if not preopen and key in INDEX_KEYS:
            # The index is calculated, not traded. Use a dated index observation,
            # not equity trade volume, to centre strikes during market hours.
            index_row = next((r for r in chain if positive(r.get("underlying_spot_price"))), {})
            index_ohlc = stock.get("ohlc")
            observed = timestamp(index_ohlc.get("ts")) if isinstance(index_ohlc, dict) else None
            if observed and observed.date() == today and observed <= now:
                index_open = positive(index_ohlc.get("open"))
                if index_open:
                    ref_spot, ref_kind, ref_as_of = index_open, "session_open", today.isoformat()
            # The dated expiry chain's underlying spot is useful for ATM strike
            # selection only. Do not label it as a verified, streamed quote.
            strike_center = positive(index_row.get("underlying_spot_price"))
        else:
            strike_center = None
        if not preopen and key not in INDEX_KEYS:
            stock_open = safe_actual(stock, opens, closes, now)
            if stock_open:
                ref_spot, ref_kind, ref_as_of = stock_open, "session_open", today.isoformat()
        if ref_spot:
            shell["underlying_reference"] = {"price": round(ref_spot, 4), "kind": ref_kind, "as_of": ref_as_of}
        center = strike_center or ref_spot
        if center:
            chain.sort(key=lambda row: (abs(float(row["strike_price"]) - center), float(row["strike_price"])))
        picks = sorted(chain[:7], key=lambda row: float(row["strike_price"]))
        descriptors = [
            (float(row["strike_price"]), side, details["instrument_key"])
            for row in picks
            for side, field in (("CE", "call_options"), ("PE", "put_options"))
            if isinstance((details := row.get(field)), dict)
            and isinstance(details.get("instrument_key"), str) and details["instrument_key"].startswith("NSE_FO|")
        ]
        index_lots = {}
        if key in INDEX_KEYS:
            index_lots = {
                (row.get("instrument_key"), row.get("instrument_type"), positive(row.get("strike_price"))): int(lot)
                for row in listed
                if row.get("expiry") == selected and row.get("underlying_key") == key
                and isinstance(row.get("instrument_key"), str) and row.get("instrument_type") in ("CE", "PE")
                and (lot := positive(row.get("lot_size"))) and lot.is_integer()
            }
            # Both API responses must agree on each listed index contract.
            descriptors = [(strike, side, cid) for strike, side, cid in descriptors if (cid, side, strike) in index_lots]
        quotes = await self._full_quotes([contract_key for _, _, contract_key in descriptors]) if descriptors else {}
        expiry_end = closes if expiry_day == today else (index_cutoff or datetime.combine(expiry_day, time(15, 45), IST))
        prior_end = datetime.combine(date.fromisoformat(prior_candle["date"]), time(15, 45), IST) if prior_candle else None
        for strike, side, contract_key in descriptors:
            row = quotes.get(contract_key, {})
            prev_premium = positive(row.get("prev_close_price"))
            actual = safe_actual(row, opens, closes, now) if not preopen else None
            vol = central = lower = upper = None
            if preopen and ref_spot and prev_spot and prev_premium and prior_end and expiry_end > opens and expiry_end > prior_end:
                vol = implied_volatility(prev_spot, strike, years_between(expiry_end, prior_end), RATE, prev_premium, side)
                if vol is not None:
                    years = years_between(expiry_end, opens)
                    lower, central, upper = sorted(
                        round(option_value(ref_spot * shift, strike, years, RATE, vol, side), 2)
                        for shift in (1 - SPOT_MOVE, 1, 1 + SPOT_MOVE)
                    )
            status = ("estimated" if central is not None else "estimate_unavailable") if preopen else (
                "traded" if actual is not None else "awaiting_first_trade" if row else "quote_unavailable"
            )
            shell["contracts"].append({
                "strike": strike, "side": side, "instrument_key": contract_key, "previous_close": prev_premium,
                "implied_volatility": round(vol * 100, 2) if vol is not None else None,
                "estimated_open": central, "estimated_low": lower, "estimated_high": upper, "actual_open": actual,
                "trade_status": status,
                "expiry_cutoff_at": shell.get("expiry_cutoff_at"),
                "lot_size": index_lots.get((contract_key, side, strike)),
                "change_from_previous_close_pct": round((actual / prev_premium - 1) * 100, 2) if actual and prev_premium else None,
                "estimated_change_from_previous_close_pct": round((central / prev_premium - 1) * 100, 2) if central is not None and prev_premium else None,
            })
        if not shell["contracts"]:
            return {**shell, "status": "unavailable", "message": "Upstox lists this expiry but did not return usable strikes."}
        if preopen:
            return {**shell, "status": "estimated", "message": "Options do not trade in NSE pre-open. These are scenarios, not exchange opening prices."}
        notice = ("This index expiry is closed. Paper fills and automatic settlement are unavailable."
                  if index_cutoff and expiry_day == today and now >= closes else
                  "An opening premium is shown only after a trade in this session can be verified.")
        return {**shell, "status": "actual", "message": notice}
