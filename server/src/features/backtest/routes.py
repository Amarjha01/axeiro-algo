from asyncio import Lock
from collections import OrderedDict
from datetime import date, datetime, timedelta
from time import monotonic
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from starlette.concurrency import run_in_threadpool

from src.features.backtest.engine import evaluate
from src.features.market.instruments import UNDERLYING_PATTERN
from src.features.market.technical import IST, clean_candles
from src.features.market.upstox import MarketDataError, UpstoxClient

router = APIRouter(prefix='/api/backtest', tags=['Strategy Lab'])
guard = Lock()
cache = OrderedDict()
broker = UpstoxClient()


def get_broker():
    return broker


async def historical(client, key, last, days):
    first = last - timedelta(days=days-1)
    cursor = first
    rows = []
    while cursor <= last:
        end = min(cursor + timedelta(days=27), last)
        path = f'/v3/historical-candle/{quote(key, safe="")}/minutes/5/{end}/{cursor}'
        payload = (await client.get(path)).get('data')
        if not isinstance(payload, dict) or not isinstance(payload.get('candles'), list):
            raise MarketDataError('unavailable', 'Upstox returned an invalid historical candle response.')
        rows.extend(payload['candles'])
        cursor = end + timedelta(days=1)
    return [bar for bar in clean_candles(rows) if first <= date.fromisoformat(bar['date'][:10]) <= last]


@router.get('/compare')
async def compare(
    instrument_key: Annotated[str, Query(pattern=UNDERLYING_PATTERN)],
    client: Annotated[UpstoxClient, Depends(get_broker)],
    days: Literal['140', '180', '240'] = '180',
    cost_bps: Annotated[float, Query(ge=0, le=100)] = 4,
    end_date: date | None = None,
):
    horizon = int(days)
    yesterday = datetime.now(IST).date() - timedelta(days=1)
    last = end_date or yesterday
    if last > yesterday or last - timedelta(days=horizon-1) < date(2022, 1, 1):
        return {'status': 'invalid_dates', 'message': 'Use completed dates only, with a start date in 2022 or later.'}
    cache_key = (instrument_key, last, horizon)
    if guard.locked():
        return {'status': 'busy', 'message': 'A backtest is already loading. Try again shortly.'}
    try:
        async with guard:
            item = cache.get(cache_key)
            if item and item[0] > monotonic():
                bars = item[1]
                cache.move_to_end(cache_key)
            else:
                bars = await historical(client, instrument_key, last, horizon)
                cache[cache_key] = monotonic() + 900, bars
                cache.move_to_end(cache_key)
                while len(cache) > 6:
                    cache.popitem(last=False)
            result = await run_in_threadpool(evaluate, bars, cost_bps)
    except MarketDataError as exc:
        return {'status': exc.status, 'message': exc.message}
    return {**result, 'instrument_key': instrument_key, 'source': 'Upstox / NSE historical 5-minute OHLC',
            'cost_bps_per_side': cost_bps, 'calendar_days_requested': horizon, 'requested_end_date': str(last),
            'execution_model': 'Underlying price only; next-bar open, stop-first if both levels touched, flat by session end.',
            'ranking_rule': '20+ validation trades, positive average R, and a majority of profitable validation folds; highest validation average R is checked on the untouched holdout (5+ trades and positive average R).'}
