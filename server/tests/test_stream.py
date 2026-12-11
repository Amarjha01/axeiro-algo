import json
import struct
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from src.config.settings import settings
from src.features.market.upstox import MarketDataError
from src.features.stream.service import FeedState, authorization_uri, subscription
from src.main import app

CALL = 'NSE_FO|45450'
TS = 1732775008661


def varint(value):
    result = []
    while value >= 128:
        result.append((value & 127) | 128)
        value >>= 7
    return bytes(result + [value])


def integer(field, value):
    return varint(field << 3) + varint(value)


def nested(field, value):
    return varint((field << 3) | 2) + varint(len(value)) + value


def decimal(field, value):
    return varint((field << 3) | 1) + struct.pack('<d', value)


def update(key=CALL, ltp=77.3):
    ltpc = decimal(1, ltp) + integer(2, TS - 200) + integer(3, 500)
    depth = integer(1, 1000) + decimal(2, 77.25) + integer(3, 500) + decimal(4, 77.35)
    full = nested(1, ltpc) + nested(2, nested(1, depth)) + integer(6, 8000)
    return integer(1, 1) + nested(2, nested(1, key.encode()) + nested(2, nested(2, nested(1, full)))) + integer(3, TS)


class StreamTests(unittest.TestCase):
    def test_wire_and_depth(self):
        state = FeedState([CALL])
        status = nested(1, nested(1, b'NSE_FO') + integer(2, 2))
        # A prior auction-end field must not shadow a confirmed normal opening.
        prior = nested(3, nested(1, b'NSE_FO') + nested(2, nested(1, b'PRE_OPEN_END')))
        self.assertEqual(state.decode(integer(1, 2) + nested(4, status + prior)), [])
        self.assertEqual(state.session, 'open')
        tick, = state.decode(update())
        self.assertEqual((tick['kind'], tick['ltp'], tick['bid'], tick['ask']), ('snapshot', 77.3, 77.25, 77.35))
        self.assertEqual((tick['bid_quantity'], tick['ask_quantity'], tick['volume']), (1000, 500, 8000))
        live, = state.decode(update(ltp=77.55))
        self.assertEqual((live['kind'], live['ltp']), ('update', 77.55))
        self.assertEqual(state.decode(update('NSE_FO|999')), [])
        self.assertEqual(state.decode(bytes([255])), [])

    def test_subscription_and_target(self):
        wire = subscription([CALL])
        self.assertIsInstance(wire, bytes)
        self.assertEqual(json.loads(wire)['data'], {'mode': 'full', 'instrumentKeys': [CALL]})
        uri = 'wss://feeder.upstox.com/feeds?code=example'
        self.assertEqual(authorization_uri({'data': {'authorized_redirect_uri': uri}}), uri)
        for bad in ('wss://upstox.com.invalid/feeds', 'ws://feeder.upstox.com/feeds', 'wss://user@feeder.upstox.com/feeds'):
            with self.assertRaises(MarketDataError):
                authorization_uri({'data': {'authorized_redirect_uri': bad}})

    def test_missing_token_no_ticks(self):
        with TestClient(app) as client, patch.object(settings, 'upstox_access_token', ''):
            response = client.get('/api/stream/options', params={'instrument_keys': CALL})
            self.assertEqual(response.status_code, 200)
            self.assertIn('text/event-stream', response.headers['content-type'])
            self.assertIn('needs_token', response.text)
            self.assertNotIn('event: tick', response.text)
            self.assertEqual(client.get('/api/stream/options', params={'instrument_keys': 'BSE_FO|100'}).status_code, 422)

    def test_index_spot_and_expiry_cutoff(self):
        from datetime import datetime, timedelta
        from src.features.market.instruments import NIFTY_50
        from src.features.market.service import IST

        state = FeedState([CALL, NIFTY_50], {CALL: datetime.now(IST) - timedelta(seconds=1)})
        state.sessions.update(NSE_EQ='open', NSE_FO='open')
        self.assertEqual(state.decode(update()), [])
        index_ltpc = nested(1, decimal(1, 24002.95))
        index_data = nested(2, nested(2, index_ltpc))
        packet = integer(1, 1) + nested(2, nested(1, NIFTY_50.encode()) + nested(2, index_data)) + integer(3, TS)
        tick, = state.decode(packet)
        self.assertEqual((tick['ltp'], tick['session_status']), (24002.95, 'open'))
        self.assertIsNone(tick['last_trade_at'])
        self.assertIsNone(tick['bid'])
        with TestClient(app) as client, patch.object(settings, 'upstox_access_token', ''):
            response = client.get('/api/stream/options', params={'instrument_keys': NIFTY_50})
            self.assertEqual(response.status_code, 200)
            self.assertIn('needs_token', response.text)
