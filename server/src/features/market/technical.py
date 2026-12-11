from collections import OrderedDict
from datetime import datetime, time, timedelta
from statistics import median
from time import monotonic
from urllib.parse import quote
from zoneinfo import ZoneInfo

from src.features.market.analytics import indicators, number
from src.features.market.upstox import MarketDataError

IST = ZoneInfo('Asia/Kolkata')
INTERVALS = {'5m': ('minutes', 5, 12), '15m': ('minutes', 15, 12), '1d': ('days', 1, 240)}
SOURCE = 'Upstox / NSE'


def parse_stamp(raw):
    try:
        if isinstance(raw, (int, float)):
            return datetime.fromtimestamp(raw / 1000, tz=IST)
        dt = datetime.fromisoformat(raw)
        return dt.astimezone(IST) if dt.tzinfo else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def clean_candles(rows, daily=False):
    out = {}
    for raw in rows:
        if not isinstance(raw, (tuple, list)) or len(raw) < 6:
            continue
        start = parse_stamp(raw[0])
        o, h, low, c, v = map(number, raw[1:6])
        if start is None or any(x is None for x in (o, h, low, c, v)):
            continue
        if low <= 0 or v < 0 or not low <= min(o, c) <= max(o, c) <= h:
            continue
        key = start.date().isoformat() if daily else start.isoformat()
        out[key] = {'date': key, 'open': o, 'high': h, 'low': low, 'close': c, 'volume': v}
    return [out[key] for key in sorted(out)]


def adjacent(a, b, interval):
    if interval == '1d':
        return timedelta(days=1) <= datetime.fromisoformat(b['date']) - datetime.fromisoformat(a['date']) <= timedelta(days=7)
    return datetime.fromisoformat(b['date']) - datetime.fromisoformat(a['date']) == timedelta(minutes=INTERVALS[interval][1])


def candle_patterns(candles, interval):
    out = []
    for idx, bar in enumerate(candles):
        o, h, low, c = (bar[k] for k in ('open', 'high', 'low', 'close'))
        span, body = h - low, abs(o - c)
        if span <= 0:
            continue
        upper, lower = h - max(o, c), min(o, c) - low
        labels = []
        prior = candles[idx - 3:idx] if idx >= 3 else []
        context = len(prior) == 3 and all(adjacent(a, b, interval) for a, b in zip(prior, prior[1:] + [bar]))
        if body <= span * .10:
            labels.append(('Doji', 'neutral'))
        elif body <= span * .35:
            if lower >= 2 * body and upper <= span * .15:
                if context and prior[0]['close'] < prior[1]['close'] < prior[2]['close']:
                    labels.append(('Hanging man', 'bearish'))
                else:
                    labels.append(('Hammer', 'bullish' if context and prior[0]['close'] > prior[1]['close'] > prior[2]['close'] else 'neutral'))
            if upper >= 2 * body and lower <= span * .15:
                if context and prior[0]['close'] > prior[1]['close'] > prior[2]['close']:
                    labels.append(('Inverted hammer', 'bullish'))
                else:
                    labels.append(('Shooting star', 'bearish' if context and prior[0]['close'] < prior[1]['close'] < prior[2]['close'] else 'neutral'))
        if idx and adjacent(candles[idx - 1], bar, interval):
            prev = candles[idx - 1]
            p, q = prev['open'], prev['close']
            if c > o and q < p and o <= q and c >= p and (o < q or c > p):
                labels.append(('Bullish engulfing', 'bullish'))
            elif c < o and q > p and o >= q and c <= p and (o > q or c < p):
                labels.append(('Bearish engulfing', 'bearish'))
        out.extend({'name': name, 'direction': direction, 'date': bar['date']} for name, direction in labels)
    return out


def swing_levels(candles):
    result = {'support': [], 'resistance': []}
    candles = candles[-100:]
    if len(candles) < 5:
        return result
    close = candles[-1]['close']
    tolerance = min(close * .005, max(close * .0005, .25 * median(c['high'] - c['low'] for c in candles)))
    for name, field, extreme in [('support', 'low', min), ('resistance', 'high', max)]:
        pivots = []
        for idx in range(2, len(candles) - 2):
            value = candles[idx][field]
            neighbors = [c[field] for j, c in enumerate(candles[idx - 2:idx + 3]) if j != 2]
            if (value < extreme(neighbors) if name == 'support' else value > extreme(neighbors)):
                pivots.append(value)
        clusters = []
        for price in sorted(pivots):
            if clusters and price - clusters[-1][0] <= tolerance:
                clusters[-1].append(price)
            else:
                clusters.append([price])
        nearby = [{'price': round(median(group), 4), 'touches': len(group)} for group in clusters
                  if (median(group) <= close if name == 'support' else median(group) >= close)]
        nearby.sort(key=lambda item: (abs(item['price'] - close), -item['touches']))
        result[name] = nearby[:3]
    return result


def payload_rows(payload, field='candles'):
    data = payload.get('data')
    if field == 'candles':
        data = data.get('candles') if isinstance(data, dict) else None
    if not isinstance(data, list):
        raise MarketDataError('unavailable', 'Upstox returned incomplete candle or schedule data.')
    return data


async def cached(service, key, ttl, load):
    cache = getattr(service, '_technical_cache', None)
    if cache is None:
        cache = service._technical_cache = OrderedDict()
    tick = monotonic()
    if key in cache and cache[key][0] > tick:
        cache.move_to_end(key)
        return cache[key][1]
    result = await load()
    cache[key] = (monotonic() + ttl, result)
    cache.move_to_end(key)
    if len(cache) > 100:
        cache.popitem(last=False)
    return result


def cash_windows(rows, day):
    windows = []
    for row in rows:
        if not isinstance(row, dict) or row.get('exchange') not in ('NSE', 'NSE_EQ'):
            continue
        start, end = parse_stamp(row.get('start_time')), parse_stamp(row.get('end_time'))
        if start is None or end is None or start.date() != day or end.date() != day:
            continue
        start = max(start, datetime.combine(day, time(9, 15), IST))
        if start < end:
            windows.append((start, end))
    return sorted(windows)


def daily_final_close(windows):
    close = windows[-1][1]
    if time(15, 30) <= close.time() < time(15, 45):
        return datetime.combine(close.date(), time(15, 45), IST)
    return close


def split_today(rows, windows, now, interval):
    if not windows:
        return [], None
    confirmed, forming = [], None
    for candle in clean_candles(rows, daily=interval == '1d'):
        start = datetime.fromisoformat(candle['date'])
        if start.date() != now.date():
            continue
        if interval == '1d':
            start, end = windows[0][0], daily_final_close(windows)
        else:
            window = next((w for w in windows if w[0] <= start < w[1]), None)
            if window is None:
                continue
            end = min(start + timedelta(minutes=INTERVALS[interval][1]), window[1])
        if start <= now:
            if now >= end:
                confirmed.append(candle)
            else:
                forming = candle
    return confirmed, forming


async def technical_payload(service, key, interval, now):
    now = now.astimezone(IST)
    today = now.date()
    day_before = today - timedelta(days=1)
    unit, step, lookback = INTERVALS[interval]
    path = quote(key, safe='')

    async def history():
        if interval == '1d':
            return await service.candles(key, today, lookback)
        from_date = today - timedelta(days=lookback)
        reply = await service.upstox.get(f'/v3/historical-candle/{path}/{unit}/{step}/{day_before}/{from_date}')
        return [bar for bar in clean_candles(payload_rows(reply)) if from_date <= datetime.fromisoformat(bar['date']).date() < today]

    async def schedule():
        return cash_windows(payload_rows(await service.upstox.get(f'/v2/market/timings/{today}'), 'windows'), today)

    prior = await cached(service, ('history', key, interval, today), 600, history)
    current, forming, notice = [], None, None
    try:
        windows = await cached(service, ('cash_schedule', today), 120, schedule)
        if windows and now >= windows[0][0]:
            async def intraday():
                return payload_rows(await service.upstox.get(f'/v3/historical-candle/intraday/{path}/{unit}/{step}'))

            if interval == '1d':
                bucket = now >= daily_final_close(windows)
            else:
                bucket = (int(now.timestamp() // (step * 60)), tuple(now >= end for _, end in windows))
            rows = await cached(service, ('intraday', key, interval, today, bucket), 8, intraday)
            current, forming = split_today(rows, windows, now, interval)
    except MarketDataError:
        notice = 'Current-session candles could not be verified. Showing completed history only.'
    finished = prior + current
    size = 65 if interval == '1d' else 100
    visible = finished[-size:]
    chart_keys = {c['date'] for c in visible}
    forming_patterns = [p for p in candle_patterns(finished[-3:] + [forming], interval) if p['date'] == forming['date']] if forming else []
    return {'status': 'ok' if finished or forming else 'no_data', 'interval': interval, 'as_of': finished[-1]['date'] if finished else None,
            'source': SOURCE, 'indicators': indicators(finished) if finished else {}, 'candles': visible, 'forming_candle': forming,
            'patterns': [p for p in candle_patterns(finished[-(size + 3):], interval) if p['date'] in chart_keys],
            'forming_patterns': forming_patterns, 'levels': swing_levels(finished),
            'message': notice or ('No candle data available for this timeframe.' if not finished and not forming else None)}
