import asyncio
import json
import logging
from datetime import datetime
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

from google.protobuf.message import DecodeError
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from src.config.settings import settings
from src.features.market.analytics import positive
from src.features.market.instruments import INDEX_KEYS
from src.features.market.option_quotes import valid_option
from src.features.market.routes import market_service
from src.features.market.service import IST, timestamp
from src.features.market.upstox import MarketDataError
from src.features.stream.wire import FeedResponse

SOURCE = 'Upstox / NSE V3'
VIX = 'NSE_INDEX|India VIX'
AUTHORIZE = '/v3/feed/market-data-feed/authorize'
WS_LOGGER = logging.getLogger('axeiro.upstox.stream')
WS_LOGGER.disabled = True
SLOTS = asyncio.Semaphore(2)
SESSION = {0: 'pre_open', 1: 'pre_open', 2: 'open', 3: 'closed', 4: 'closed', 5: 'closed'}


def iso(value):
    parsed = timestamp(value) if value else None
    return parsed.isoformat() if parsed else None


def sse(event, payload):
    return f'event: {event}\ndata: {json.dumps(payload, separators=(",", ":"), allow_nan=False)}\n\n'


def status_event(status, session_status='unknown', message=None):
    payload = {'status': status, 'session_status': session_status, 'source': SOURCE, 'as_of': datetime.now(IST).isoformat()}
    if message is not None:
        payload['message'] = message
    return sse('status', payload)


def authorization_uri(payload):
    data = payload.get('data')
    value = data.get('authorized_redirect_uri') if isinstance(data, dict) else None
    if isinstance(value, str):
        try:
            parsed = urlsplit(value)
            host = parsed.hostname or ''
            if (parsed.scheme == 'wss' and host.endswith('.upstox.com') and parsed.port in (None, 443)
                and not parsed.username and not parsed.password and not parsed.fragment):
                return value
        except ValueError:
            pass
    raise MarketDataError('unavailable', 'Upstox did not supply a verified secure stream endpoint.')


def subscription(keys):
    return json.dumps({'guid': str(uuid4()), 'method': 'sub', 'data': {'mode': 'full', 'instrumentKeys': keys}},
                      separators=(',', ':')).encode('utf-8')


class FeedState:
    def __init__(self, keys, expiry_cutoffs=None):
        self.expiry_cutoffs = expiry_cutoffs or {}
        self.keys = set(keys)
        self.segments = {key.split('|', 1)[0] for key in keys}
        self.seen = set()
        self.sessions = {}

    @property
    def session(self):
        primary = ('NSE_FO' if 'NSE_FO' in self.segments else 'NSE_EQ' if 'NSE_EQ' in self.segments else 'NSE_INDEX')
        return self.segment_session(primary)

    def segment_session(self, segment):
        if segment == 'NSE_INDEX':
            return self.sessions.get(segment, self.sessions.get('NSE_EQ', 'unknown'))
        return self.sessions.get(segment, 'unknown')

    def decode(self, raw):
        if not isinstance(raw, bytes):
            return []
        try:
            msg = FeedResponse.FromString(raw)
        except DecodeError:
            return []
        if msg.HasField('marketInfo'):
            for segment, state in msg.marketInfo.segmentStatus.items():
                self.sessions[segment] = SESSION.get(state, 'unknown')
            for segment, preopen in msg.marketInfo.preOpenSessionStatus.items():
                if preopen.status in ('PRE_OPEN_START', 'PRE_OPEN_M_END', 'PRE_OPEN_END') and self.sessions.get(segment) != 'open':
                    self.sessions[segment] = 'pre_open'
        if msg.type not in (0, 1) or not msg.currentTs:
            return []
        snapshot = timestamp(msg.currentTs)
        if not snapshot:
            return []
        snapshot_time = snapshot.isoformat()
        now = datetime.now(IST)
        ticks = []
        for key, row in msg.feeds.items():
            if key not in self.keys:
                continue
            cutoff = self.expiry_cutoffs.get(key)
            if cutoff and max(snapshot, now) >= cutoff:
                continue
            ltpc = None
            levels = ()
            volume = None
            if row.HasField('fullFeed'):
                if row.fullFeed.HasField('marketFF'):
                    full = row.fullFeed.marketFF
                    ltpc = full.ltpc if full.HasField('ltpc') else None
                    levels = full.marketLevel.bidAskQuote
                    volume = full.vtt or None
                elif row.fullFeed.HasField('indexFF'):
                    full = row.fullFeed.indexFF
                    ltpc = full.ltpc if full.HasField('ltpc') else None
            elif row.HasField('firstLevelWithGreeks'):
                full = row.firstLevelWithGreeks
                ltpc = full.ltpc if full.HasField('ltpc') else None
                levels = (full.firstDepth,) if full.HasField('firstDepth') else ()
                volume = full.vtt or None
            elif row.HasField('ltpc'):
                ltpc = row.ltpc
            bids = [(float(level.bidP), level.bidQ) for level in levels if positive(level.bidP) and level.bidQ > 0]
            asks = [(float(level.askP), level.askQ) for level in levels if positive(level.askP) and level.askQ > 0]
            bid, bid_qty = max(bids, key=lambda pair: pair[0], default=(None, None))
            ask, ask_qty = min(asks, key=lambda pair: pair[0], default=(None, None))
            ltp = positive(ltpc.ltp) if ltpc is not None else None
            if ltp is None and bid is None and ask is None:
                continue
            kind = 'snapshot' if msg.type == 0 or key not in self.seen else 'update'
            self.seen.add(key)
            ticks.append({'instrument_key': key, 'kind': kind, 'ltp': ltp, 'bid': bid, 'ask': ask,
                          'bid_quantity': bid_qty, 'ask_quantity': ask_qty, 'volume': volume,
                          'last_trade_quantity': ltpc.ltq if ltpc is not None and ltpc.ltq > 0 else None,
                          'last_trade_at': iso(ltpc.ltt) if ltpc is not None else None,
                          'quote_as_of': snapshot_time, 'source': SOURCE,
                          'expiry_cutoff_at': cutoff.isoformat() if cutoff else None,
                          'session_status': self.segment_session(key.split('|', 1)[0])})
        return ticks


async def validate_keys(keys):
    if all(key == VIX or key in INDEX_KEYS for key in keys):
        return []
    await market_service._load_catalogue()
    stocks = {row['instrument_key'] for row in market_service.catalogue}
    today = datetime.now(IST).date()
    return [key for key in keys if key != VIX and key not in INDEX_KEYS and key not in stocks
            and not valid_option(market_service.option_catalogue.get(key), key, today)]


async def events(keys):
    if not settings.upstox_access_token.strip():
        yield status_event('needs_token', message='Set UPSTOX_ACCESS_TOKEN on the server to use live market data.')
        return
    if SLOTS.locked():
        yield status_event('unavailable', message='Two market feeds are already active. Close an unused tab and retry.')
        return
    async with SLOTS:
        yield status_event('connecting')
        try:
            invalid = await validate_keys(keys)
        except MarketDataError as exc:
            yield status_event(exc.status, message=exc.message)
            return
        rejected = set(invalid)
        keys = [key for key in keys if key not in rejected]
        if not keys:
            yield status_event('unavailable', message='No selected instruments have an active NSE market-data subscription.')
            return
        expiry_cutoffs = {key: timestamp(meta['expiry_cutoff_at'])
                          for key in keys
                          if (meta := valid_option(market_service.option_catalogue.get(key), key, datetime.now(IST).date()))
                          and meta['expiry_cutoff_at']}
        partial = 'Expired or unsupported contracts were skipped.' if invalid else None
        failures = 0
        while True:
            stable_from = None
            try:
                auth = await market_service.upstox.get(AUTHORIZE)
                target = authorization_uri(auth)
                async with connect(target, logger=WS_LOGGER, open_timeout=8, close_timeout=2,
                                   ping_interval=20, ping_timeout=20, max_size=512 * 1024, max_queue=16) as ws:
                    await ws.send(subscription(keys))
                    stable_from = last_tick = monotonic()
                    state = FeedState(keys, expiry_cutoffs)
                    stale = False
                    yield status_event('connected', message=partial)
                    while True:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=10)
                        except TimeoutError:
                            if state.session in ('unknown', 'open') and not stale and monotonic() - last_tick >= 20:
                                stale = True
                                yield status_event('stale', state.session, 'No recent broker updates. Last prices may be stale.')
                            else:
                                yield ': keep-alive\n\n'
                            continue
                        initial_state = state.session
                        ticks = state.decode(raw)
                        if ticks:
                            last_tick = monotonic()
                        if state.session != initial_state or (stale and ticks):
                            stale = False
                            yield status_event('connected', state.session, partial)
                        elif not stale and state.session in ('unknown', 'open') and monotonic() - last_tick >= 20:
                            stale = True
                            yield status_event('stale', state.session, 'No recent broker updates. Last prices may be stale.')
                        for tick in ticks:
                            yield sse('tick', tick)
            except MarketDataError as exc:
                if exc.status == 'needs_token':
                    yield status_event('needs_token', message=exc.message)
                    return
            except (OSError, WebSocketException, TimeoutError, ImportError, ValueError):
                pass
            if stable_from is not None and monotonic() - stable_from >= 30:
                failures = 0
            failures += 1
            if failures > 4:
                yield status_event('unavailable', message='Could not connect to the Upstox feed. Check access and retry.')
                return
            yield status_event('reconnecting', message='Upstox stream disconnected. Reconnecting without filling missing ticks.')
            await asyncio.sleep(2 ** (failures - 1))
