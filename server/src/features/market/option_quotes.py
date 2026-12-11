import asyncio
import re
from datetime import datetime, time, timedelta
from time import monotonic

from src.features.market.analytics import positive
from src.features.market.instruments import index_expiry_cutoff
from src.features.market.service import IST, SOURCE, object_rows, timestamp
from src.features.market.upstox import MarketDataError

OPTION_KEY = re.compile(r'NSE_FO\|[0-9]{1,12}')
MAX_KEYS = 25
QUOTE_AGE = timedelta(seconds=15)
TRADE_AGE = timedelta(seconds=90)
SKEW = timedelta(seconds=2)


def units(value):
    n = positive(value)
    return int(n) if n is not None and n.is_integer() else None


def best_level(depth, side):
    raw = depth.get(side) if isinstance(depth, dict) else None
    levels = []
    if isinstance(raw, list):
        for row in raw:
            if isinstance(row, dict):
                p, q = positive(row.get('price')), units(row.get('quantity'))
                if p is not None and q is not None:
                    levels.append((p, q))
    if not levels:
        return None, None
    best = max if side == 'buy' else min
    return best(levels, key=lambda level: level[0])


def valid_option(raw, key, day):
    if not raw or not isinstance(raw.get('underlying_key'), str):
        return None
    expiry = raw.get('expiry')
    expiration = timestamp(expiry)
    try:
        expiry_day = expiration.date() if expiration else datetime.fromisoformat(expiry).date()
    except (TypeError, ValueError):
        return None
    strike = positive(raw.get('strike_price'))
    lot = units(raw.get('lot_size'))
    if expiry_day < day or not strike or not lot:
        return None
    cutoff = index_expiry_cutoff(raw['underlying_key'], expiry_day, IST)
    return {'instrument_key': key, 'symbol': raw.get('trading_symbol') or key,
            'expiry_cutoff_at': cutoff.isoformat() if cutoff else None,
            'underlying_key': raw['underlying_key'], 'strike': strike, 'side': raw['instrument_type'],
            'expiry': expiry_day.isoformat(), 'lot_size': lot}


async def session_windows(service, day):
    cached = service.option_session_cache
    if cached and cached[0] == day and monotonic() < cached[1]:
        return cached[2]
    timings = await service.upstox.get(f'/v2/market/timings/{day}')
    windows = []
    for row in object_rows(timings):
        if row.get('exchange') not in ('NFO', 'NSE_FO'):
            continue
        start, end = timestamp(row.get('start_time')), timestamp(row.get('end_time'))
        if start and end and start.date() == day:
            start = max(start, datetime.combine(day, time(9, 15), IST))
            if start < end:
                windows.append((start, end))
    service.option_session_cache = (day, monotonic() + 300, windows)
    return windows


def session_state(windows, live, now):
    if not windows:
        return 'closed', None
    if now < min(start for start, _ in windows):
        return 'pre_open', None
    if now >= max(end for _, end in windows):
        return 'closed', None
    start = next((start for start, end in windows if start <= now < end), None)
    if start is None:
        return 'halted', None
    row = live.get('data') if isinstance(live, dict) else None
    if not isinstance(row, dict) or row.get('exchange') not in ('NFO', 'NSE_FO'):
        return 'unknown', start
    updated = timestamp(row.get('last_updated'))
    if not updated or updated.date() != now.date() or updated > now + SKEW:
        return 'unknown', start
    return ('open' if row.get('status') == 'NORMAL_OPEN' else 'halted'), start


def build_row(meta, record, session_status, session_start, now):
    ltp = positive(record.get('last_price'))
    snapshot = timestamp(record.get('timestamp'))
    trade = timestamp(record.get('last_trade_time'))
    bid, bid_qty = best_level(record.get('depth'), 'buy')
    ask, ask_qty = best_level(record.get('depth'), 'sell')
    expiry_close = timestamp(meta.get('expiry_cutoff_at'))
    if expiry_close and now >= expiry_close:
        status = 'expiry_closed'
        ltp = bid = ask = bid_qty = ask_qty = None
    elif not record or session_status == 'unknown':
        status = 'unavailable'
    elif session_status != 'open':
        status = 'market_closed'
    elif (not snapshot or not trade or not ltp or not positive(record.get('volume'))
          or not session_start <= trade <= now + SKEW or trade > snapshot + SKEW
          or not session_start <= snapshot <= now + SKEW
          or now - snapshot > QUOTE_AGE or now - trade > TRADE_AGE):
        status = 'stale'
    elif bid is not None and ask is not None and bid > ask:
        status = 'unavailable'
    else:
        status = 'live'
    return {**meta, 'ltp': ltp, 'bid': bid, 'ask': ask, 'bid_quantity': bid_qty, 'ask_quantity': ask_qty,
            'last_trade_at': trade.isoformat() if trade else None,
            'quote_as_of': snapshot.isoformat() if snapshot else None, 'status': status}


async def read_option_quotes(service, instrument_keys, now=None):
    def clock():
        return (now if now is not None else datetime.now(IST)).astimezone(IST)

    started = clock()
    day = started.date()
    result = {'status': 'ok', 'source': SOURCE, 'session_date': day.isoformat(),
              'as_of': started.isoformat(), 'session_status': 'unknown', 'quotes': []}
    if not 1 <= len(instrument_keys) <= MAX_KEYS or any(not OPTION_KEY.fullmatch(key) for key in instrument_keys):
        return {**result, 'status': 'invalid_request', 'message': 'Supply 1–25 NSE_FO option instrument keys.'}
    keys = list(dict.fromkeys(instrument_keys))
    try:
        windows = await session_windows(service, day)
        await service._load_catalogue()
        metadata = {key: valid_option(service.option_catalogue.get(key), key, day) for key in keys}
        actual_keys = [key for key in keys if metadata[key]]
        if actual_keys:
            if any(start <= started < end for start, end in windows):
                quotes, live = await asyncio.gather(
                    service._full_quotes(actual_keys), service.upstox.get('/v2/market/status/NFO'))
            else:
                quotes, live = await service._full_quotes(actual_keys), None
        else:
            quotes, live = {}, None
    except MarketDataError as exc:
        return {**result, 'as_of': clock().isoformat(), 'status': exc.status, 'message': exc.message}

    checked = clock()
    state, opens = session_state(windows, live, checked)
    closes = next((end for start, end in windows if start == opens and checked < end), None)
    return {**result, 'as_of': checked.isoformat(), 'session_status': state,
            'session_closes_at': closes.isoformat() if closes else None, 'quotes': [
        build_row(metadata[key], quotes.get(key, {}), state, opens, checked)
        if metadata[key] else {'instrument_key': key, 'status': 'invalid_contract'}
        for key in keys
    ]}
