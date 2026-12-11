from __future__ import annotations

import asyncio
import gzip
import json
import math
from datetime import datetime, time, timedelta, timezone
from functools import lru_cache
from time import monotonic
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

from src.features.market.upstox import MarketDataError, UpstoxClient

IST = ZoneInfo("Asia/Kolkata")
NIFTY = "NSE_INDEX|Nifty 50"
VIX = "NSE_INDEX|India VIX"
GLOBAL_CATALOG_URL = "https://assets.upstox.com/market-quote/instruments/exchange/global.json.gz"
QUOTE_PATH = "/v3/market-quote/quotes"
# Display-name aliases from the official Global Instruments documentation; resolve exact keys
# from the broker catalogue rather than guessing them from display symbols.
BENCHMARKS = (
    ("S&P 500", ("S&P", "S&P 500", "S&P500"), "US"),
    ("DAX", ("DAX", "DAX 40"), "Europe"),
    ("Nikkei 225", ("NIKKEI 225", "NIKKEI225"), "Asia"),
)
GLOBAL_FLAT_THRESHOLD = 0.10


def _number(raw: object) -> float | None:
    if isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def _positive(raw: object) -> float | None:
    value = _number(raw)
    return value if value is not None and value > 0 else None


def _timestamp(raw: object) -> datetime | None:
    if isinstance(raw, str):
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            pass
        else:
            return dt if dt.tzinfo is not None else None
    value = _positive(raw)
    if value is not None:
        try:
            return datetime.fromtimestamp(value / 1000, timezone.utc)
        except (OverflowError, OSError, ValueError):
            pass
    return None


def _pct(value: float | None, base: float | None) -> float | None:
    if value is None or base is None:
        return None
    result = 100 * (value / base - 1)
    return round(result, 4) if math.isfinite(result) else None


def _direction(change: float | None, threshold: float = GLOBAL_FLAT_THRESHOLD) -> str:
    if change is None:
        return "unavailable"
    if change > threshold:
        return "up"
    if change < -threshold:
        return "down"
    return "flat"


def _map_quotes(payload: dict, keys: tuple[str, ...]) -> dict:
    data = payload.get("data")
    if not isinstance(data, dict):
        return {}
    by_key = {}
    for key in keys:
        named = data.get(key.replace("|", ":", 1))
        doc = named if isinstance(named, dict) else None
        if doc is not None and doc.get("instrument_token") not in (key, None):
            doc = None
        if doc is None:
            doc = next(
                (
                    item for item in data.values()
                    if isinstance(item, dict) and item.get("instrument_token") == key
                ),
                None,
            )
        if doc is not None:
            by_key[key] = doc
    return by_key


def _quote_card(symbol: str, label: str, quote_data: dict | None, as_of: datetime,
                delay: int | None = None, region: str | None = None) -> dict:
    raw = quote_data or {}
    raw_value = _positive(raw.get("last_price"))
    previous_close = _positive(raw.get("prev_close_price"))
    # `timestamp` is response-generation time; it cannot prove a fresh market observation.
    observed = _timestamp(raw.get("last_trade_time"))
    if observed is not None and observed > as_of:
        observed = None
    dated = raw.get("ohlc")
    session_time = _timestamp(dated.get("ts")) if isinstance(dated, dict) else None
    if session_time is not None and session_time > as_of:
        session_time = None
    # A closed global market can validly carry its prior-session snapshot, but do not
    # include quotes >36 hours old in the directional breadth calculation.
    max_age = timedelta(hours=36) if region else timedelta(minutes=20)
    is_fresh = observed is not None and as_of - observed <= max_age
    status = "unavailable" if raw_value is None else ("ok" if is_fresh else "stale")
    change = _pct(raw_value, previous_close)
    return {
        "status": status,
        "label": label,
        "symbol": symbol,
        "source": "Upstox",
        "observed_at": observed.isoformat() if observed else None,
        "session_date": session_time.astimezone(IST).date().isoformat() if session_time and not region else None,
        "value": raw_value,
        "change_pct": change,
        "previous_close": previous_close,
        "trend": _direction(change) if is_fresh else "unavailable",
        "data_delay_seconds": delay,
        "region": region,
        "trend_basis": "Change against the previous session close.",
    }


def _nifty_intraday(card: dict, candles: object, as_of: datetime) -> None:
    card["intraday_change_pct"] = None
    card["trend"] = "unavailable"
    card["trend_basis"] = "Waiting for completed 5-minute candles from today’s NSE session."
    if not isinstance(candles, list):
        return
    local_now = as_of.astimezone(IST)
    session_date = local_now.date()
    rows = {}
    for row in candles:
        if not isinstance(row, (list, tuple)) or len(row) < 5:
            continue
        stamp = _timestamp(row[0])
        opening, closing = _positive(row[1]), _positive(row[4])
        if not stamp or opening is None or closing is None:
            continue
        stamp = stamp.astimezone(IST)
        if (stamp.date() == session_date and time(9, 15) <= stamp.time() <= time(15, 25)
                and stamp + timedelta(minutes=5) <= local_now):
            rows[stamp] = (opening, closing)
    if not rows or min(rows).time() != time(9, 15):
        return
    first, last = min(rows), max(rows)
    last_end = last + timedelta(minutes=5)
    card["trend_observed_at"] = last_end.isoformat()
    regular_close = datetime.combine(session_date, time(15, 30), IST)
    expected_as_of = min(local_now, regular_close)
    if expected_as_of - last_end > timedelta(minutes=15):
        card["trend_basis"] = "Today’s latest completed 5-minute candle is stale."
        return
    change = _pct(rows[last][1], rows[first][0])
    card["intraday_change_pct"] = change
    card["trend"] = _direction(change)
    card["trend_basis"] = (
        "Latest completed 5-minute close versus the 09:15 IST candle open; "
        "flat within ±0.10%."
    )


def _benchmarks(catalogue: list) -> list:
    found = {}
    for row in catalogue:
        if not isinstance(row, dict) or row.get("segment") != "GLOBAL_INDEX":
            continue
        key = row.get("instrument_key")
        if not isinstance(key, str) or not key.startswith("GLOBAL_INDEX|"):
            continue
        name = str(row.get("name", "")).strip().upper()
        symbol = str(row.get("trading_symbol", "")).strip().upper()
        for label, aliases, region in BENCHMARKS:
            if label not in found and (name in aliases or symbol in aliases):
                raw_delay = str(row.get("latency", "")).split(maxsplit=1)
                delay = _positive(raw_delay[0]) if raw_delay else None
                found[label] = (key, int(delay) if delay else None)
    return [(label, region, *found.get(label, (None, None))) for label, _, region in BENCHMARKS]


def _breadth(components: list[dict]) -> dict:
    considered = [
        card for card in components
        if card["status"] == "ok" and card["trend"] in ("up", "down", "flat")
    ]
    up = sum(card["trend"] == "up" for card in considered)
    down = sum(card["trend"] == "down" for card in considered)
    flat = len(considered) - up - down
    if len(considered) < 2:
        status, trend = "unavailable", "unavailable"
    else:
        status = "ok" if len(considered) == len(components) else "partial"
        size = len(considered)
        trend = (
            "up" if up > size / 2
            else "down" if down > size / 2
            else "flat" if flat == size
            else "mixed"
        )
    observations = [_timestamp(card.get("observed_at")) for card in considered]
    oldest = min((dt for dt in observations if dt), default=None)
    return {
        "status": status,
        "label": "Global index breadth",
        "source": "Upstox · delayed index quotes",
        "observed_at": oldest.isoformat() if oldest else None,
        "trend": trend,
        "trend_basis": (
            "At least two of US, Europe and Asia required. Majority direction versus each index’s "
            "previous close; flat within ±0.10%. Delayed or last-session quotes from "
            "different local trading hours, not synchronized live prices."
        ),
        "counts": {"up": up, "down": down, "flat": flat},
        "components": components,
    }


class ContextService:
    def __init__(self, broker: UpstoxClient | None = None):
        self.broker = broker or UpstoxClient()
        self._catalogue: list = []
        self._catalogue_until = 0.0
        self._catalogue_lock = asyncio.Lock()

    async def _global_instruments(self) -> list:
        if monotonic() < self._catalogue_until:
            return self._catalogue
        async with self._catalogue_lock:
            if monotonic() < self._catalogue_until:
                return self._catalogue
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    resp = await client.get(GLOBAL_CATALOG_URL)
                    resp.raise_for_status()
                raw = resp.content
                catalogue = json.loads(gzip.decompress(raw) if raw.startswith(b"\x1f\x8b") else raw)
                if not isinstance(catalogue, list) or not catalogue:
                    raise ValueError("Expected a non-empty global instrument list")
                self._catalogue = catalogue
                self._catalogue_until = monotonic() + 6 * 3600
            except (httpx.HTTPError, OSError, EOFError, ValueError, ImportError):
                self._catalogue_until = monotonic() + 60
            return self._catalogue

    async def _quotes(self, keys: tuple[str, ...]) -> tuple[dict, str | None]:
        if not keys:
            return {}, None
        try:
            payload = await self.broker.get(QUOTE_PATH, {"instrument_key": ",".join(keys)})
        except MarketDataError as error:
            return {}, error.message
        return _map_quotes(payload, keys), None

    async def _candles(self) -> list:
        try:
            result = await self.broker.get(f"/v3/historical-candle/intraday/{quote(NIFTY, safe='')}/minutes/5")
        except MarketDataError:
            return []
        data = result.get("data")
        rows = data.get("candles") if isinstance(data, dict) else None
        return rows if isinstance(rows, list) else []

    async def snapshot(self, as_of: datetime | None = None) -> dict:
        cash, candles = await asyncio.gather(self._quotes((NIFTY, VIX)), self._candles())
        cash_quotes, cash_error = cash
        local_now = (as_of or datetime.now(IST)).astimezone(IST)
        nifty = _quote_card(NIFTY, "Nifty 50", cash_quotes.get(NIFTY), local_now)
        vix = _quote_card(VIX, "India VIX", cash_quotes.get(VIX), local_now)
        latest = (as_of or datetime.now(IST)).astimezone(IST)
        _nifty_intraday(nifty, candles, latest)
        if nifty["status"] != "ok" and nifty["trend"] != "unavailable":
            nifty["status"] = "partial"
        vix["trend_basis"] = "Change in the volatility index, not a stock market direction signal."
        catalogue = await self._global_instruments() if not cash_error else []
        symbols = _benchmarks(catalogue)
        raw, global_error = await self._quotes(tuple(key for _, _, key, _ in symbols if key))
        latest = (as_of or datetime.now(IST)).astimezone(IST)
        global_context = _breadth([
            _quote_card(key or label, label, raw.get(key), latest, delay, region)
            for label, region, key, delay in symbols
        ])
        warnings = list(dict.fromkeys(error for error in (cash_error, global_error) if error))
        if not catalogue and not cash_error:
            warnings.append("The Upstox global instrument catalogue is temporarily unavailable.")
        return {"as_of": latest.isoformat(), "nifty": nifty, "india_vix": vix,
                "global": global_context, "warnings": warnings}


@lru_cache(maxsize=1)
def get_context_service() -> ContextService:
    return ContextService()
