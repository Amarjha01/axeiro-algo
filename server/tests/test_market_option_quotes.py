import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.features.market import routes
from src.features.market.service import IST, MarketService
from src.features.market.upstox import MarketDataError
from src.main import app

CALL = 'NSE_FO|12345'
PUT = 'NSE_FO|12346'
FUT = 'NSE_FO|12347'
INDEX_CALL = 'NSE_FO|12348'
LATER_INDEX = 'NSE_FO|12349'
OTHER_INDEX = 'NSE_FO|12350'


def at(hms):
    return datetime.fromisoformat(f'2026-12-10T{hms}').replace(tzinfo=IST)


def msec(dt):
    return int(dt.timestamp() * 1000)


class Broker:
    def __init__(self, now=None, *, stale_trade=False, stale_snapshot=False, halted=False, holiday=False,
                 auth_error=False, crossed=False):
        self.now = now or at('09:24:01')
        self.stale_trade = stale_trade
        self.stale_snapshot = stale_snapshot
        self.halted = halted
        self.holiday = holiday
        self.auth_error = auth_error
        self.crossed = crossed
        self.quoted = []

    async def instruments(self):
        base = {'segment': 'NSE_FO', 'underlying_type': 'EQUITY', 'underlying_key': 'NSE_EQ|INE002A01018',
                'expiry': msec(datetime(2026, 12, 29, tzinfo=IST)), 'strike_price': 1500,
                'lot_size': 500, 'trading_symbol': 'RELIANCE 1500 CE 29 DEC 26'}
        return [{**base, **extra, 'instrument_type': side, 'instrument_key': key}
                for key, side, extra in [(CALL, 'CE', {}), (PUT, 'PE', {}), (FUT, 'FUT', {}),
                (INDEX_CALL, 'CE', {'underlying_type': 'INDEX', 'underlying_key': 'NSE_INDEX|Nifty 50',
                                    'expiry': msec(at('23:59:59')), 'lot_size': 65}),
                (LATER_INDEX, 'PE', {'underlying_type': 'INDEX', 'underlying_key': 'NSE_INDEX|Nifty 50'}),
                (OTHER_INDEX, 'PE', {'underlying_type': 'INDEX', 'underlying_key': 'NSE_INDEX|Nifty Bank'})]]

    async def get(self, path, params=None):
        if self.auth_error:
            raise MarketDataError('needs_token', 'Set UPSTOX_ACCESS_TOKEN.')
        if path.startswith('/v2/market/timings/'):
            return {'data': [] if self.holiday else [
                {'exchange': 'NFO', 'start_time': msec(at('09:00:00')), 'end_time': msec(at('15:45:00'))}
            ]}
        if path == '/v2/market/status/NFO':
            return {'data': {'exchange': 'NFO', 'status': 'NORMAL_CLOSE' if self.halted else 'NORMAL_OPEN',
                             'last_updated': msec(at('09:15:00'))}}
        if path == '/v3/market-quote/quotes':
            keys = params['instrument_key'].split(',')
            self.quoted.extend(keys)
            result = {}
            for key in keys:
                if key not in (CALL, INDEX_CALL, LATER_INDEX):
                    continue
                result[key] = {
                    'instrument_token': key,
                    'last_price': 18.25,
                    'volume': 1000,
                    'timestamp': (self.now - timedelta(seconds=30 if self.stale_snapshot else 1)).isoformat(),
                    'last_trade_time': msec(self.now - (timedelta(days=1) if self.stale_trade else timedelta(seconds=3))),
                    'depth': {'buy': [{'price': 0, 'quantity': 100}, {'price': 20 if self.crossed else 18.2, 'quantity': 500}],
                              'sell': [{'price': 18.9, 'quantity': 500}, {'price': 18.5, 'quantity': 1000}]},
                }
            return {'data': result}
        raise AssertionError(path)


class LiveOptionQuotes(unittest.TestCase):
    def request(self, broker, keys):
        service = MarketService()
        service.upstox = broker
        quotes_method = service.option_quotes

        async def pinned(instrument_keys):
            return await quotes_method(instrument_keys, broker.now)

        service.option_quotes = pinned
        with patch.object(routes, 'market_service', service), TestClient(app) as client:
            return client.get('/api/market/option-quotes', params={'instrument_keys': ','.join(keys)})

    def test_live_depth_and_contract_identity(self):
        broker = Broker()
        data = self.request(broker, [CALL, FUT, OTHER_INDEX, PUT, CALL]).json()
        self.assertEqual(data['session_status'], 'open')
        self.assertTrue(data['session_closes_at'].startswith('2026-12-10T15:45:00'))
        call, fut, index, missing = data['quotes']
        self.assertEqual(call['status'], 'live')
        self.assertEqual((call['ltp'], call['bid'], call['ask']), (18.25, 18.2, 18.5))
        self.assertEqual((call['lot_size'], call['bid_quantity'], call['ask_quantity']), (500, 500, 1000))
        self.assertEqual(call['underlying_key'], 'NSE_EQ|INE002A01018')
        self.assertEqual(call['expiry'], '2026-12-29')
        self.assertEqual(call['side'], 'CE')
        self.assertEqual([x['status'] for x in (fut, index, missing)], ['invalid_contract', 'invalid_contract', 'unavailable'])
        self.assertEqual(broker.quoted, [CALL, PUT])

    def test_open_session_rejects_stale_trade_or_snapshot_or_crossed_book(self):
        for kwargs, expected in [({'stale_trade': True}, 'stale'), ({'stale_snapshot': True}, 'stale'),
                                 ({'crossed': True}, 'unavailable')]:
            with self.subTest(**kwargs):
                data = self.request(Broker(**kwargs), [CALL]).json()
                self.assertEqual(data['session_status'], 'open')
                self.assertEqual(data['quotes'][0]['status'], expected)

    def test_blocks_preopen_holiday_halt_and_postclose(self):
        for broker, expected in [(Broker(now=at('09:08:00')), 'pre_open'), (Broker(holiday=True), 'closed'),
                                 (Broker(halted=True), 'halted'), (Broker(now=at('15:45:10')), 'closed')]:
            with self.subTest(expected=expected):
                data = self.request(broker, [CALL]).json()
                self.assertEqual(data['session_status'], expected)
                self.assertEqual(data['quotes'][0]['status'], 'market_closed')

    def test_needs_token_and_input_bounds(self):
        data = self.request(Broker(auth_error=True), [CALL]).json()
        self.assertEqual(data['status'], 'needs_token')
        self.assertEqual(data['quotes'], [])
        self.assertEqual(self.request(Broker(), ['NSE_EQ|INE002A01018']).status_code, 422)
        self.assertEqual(self.request(Broker(), [CALL] * 26).status_code, 422)

    def test_mixed_market_cutoff(self):
        for hms, status in [('15:29:59', 'live'), ('15:30:00', 'expiry_closed'), ('15:44:59', 'expiry_closed')]:
            with self.subTest(hms=hms):
                data = self.request(Broker(now=at(hms)), [INDEX_CALL, LATER_INDEX, CALL]).json()
                expiry, later, stock = data['quotes']
                self.assertEqual(data['session_status'], 'open')
                self.assertEqual(expiry['lot_size'], 65)
                self.assertEqual(expiry['status'], status)
                self.assertTrue(expiry['expiry_cutoff_at'].endswith('15:30:00+05:30'))
                self.assertEqual([later['status'], stock['status']], ['live', 'live'])
                if status == 'expiry_closed':
                    self.assertIsNone(expiry['bid'])
                    self.assertIsNone(expiry['ltp'])
