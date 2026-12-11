import unittest
from datetime import date
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.features.market import routes
from src.features.market.instruments import NIFTY_50
from src.features.market.service import MarketService
from src.main import app
from test_market_option_quotes import at, msec


class IndexMarketTests(unittest.TestCase):
    def test_exact_index_chain_and_open_cutoff(self):
        first, next_expiry = '2026-12-10', '2026-12-15'

        class Broker:
            async def get(self, path, params=None):
                if path == '/v2/option/contract':
                    assert params['instrument_key'] == NIFTY_50
                    return {'data': [{'expiry': expiry, 'instrument_key': key, 'instrument_type': 'CE',
                                      'underlying_key': NIFTY_50, 'strike_price': 24100, 'lot_size': 65}
                                     for expiry, key in ((first, 'NSE_FO|12345'), (next_expiry, 'NSE_FO|12346'))]}
                if path.startswith('/v2/market/timings/'):
                    return {'data': [{'exchange': 'NFO', 'start_time': msec(at('09:00:00')),
                                      'end_time': msec(at('15:45:00'))}]}
                if path == '/v2/option/chain':
                    chosen = params['expiry_date']
                    return {'data': [{'underlying_key': NIFTY_50, 'expiry': chosen, 'strike_price': 24100,
                                      'underlying_spot_price': 24130,
                                      'call_options': {'instrument_key': 'NSE_FO|12345' if chosen == first else 'NSE_FO|12346'},
                                      'put_options': {'instrument_key': 'NSE_FO|99999'}}]}
                if path == '/v3/market-quote/quotes':
                    key = params['instrument_key']
                    # A trade timestamp *after* the 15:30 expiry close must not validate the opening premium.
                    assert key in (NIFTY_50, 'NSE_FO|12345', 'NSE_FO|12346'), key
                    return {'data': {key: {'instrument_token': key, 'prev_close_price': 24200 if key == NIFTY_50 else 99,
                                           'volume': 0 if key == NIFTY_50 else 65,
                                           'last_trade_time': msec(at('15:31:00')),
                                           'ohlc': {'ts': msec(at('09:15:00')),
                                                    'open': 24090 if key == NIFTY_50 else 101}}}}
                raise AssertionError(path)

        service = MarketService()
        service.upstox = Broker()
        chain = service.options

        async def pinned(key, expiry, spot):
            return await chain(key, expiry, spot, now=at('15:32:00'))

        async def technical(key, interval):
            return {'instrument_key': key, 'interval': interval}

        service.options, service.technical = pinned, technical
        with patch.object(routes, 'market_service', service), TestClient(app) as client:
            params = {'instrument_key': NIFTY_50}
            default = client.get('/api/market/options', params=params).json()
            self.assertEqual(default['expiry'], next_expiry)
            self.assertEqual(default['contracts'][0]['actual_open'], 101)
            closed = client.get('/api/market/options', params={**params, 'expiry': date.fromisoformat(first)}).json()
            self.assertEqual(closed['expiry'], first)
            self.assertEqual(closed['expiries'], [first, next_expiry])
            self.assertEqual(len(closed['contracts']), 1)
            self.assertEqual(closed['contracts'][0]['lot_size'], 65)
            self.assertIsNone(closed['contracts'][0]['actual_open'])
            self.assertEqual(closed['underlying_reference']['price'], 24090)
            self.assertTrue(closed['expiry_cutoff_at'].endswith('15:30:00+05:30'))
            self.assertIn('expiry is closed', closed['message'])
            for interval in ('5m', '15m', '1d'):
                response = client.get('/api/market/technical', params={**params, 'interval': interval})
                self.assertEqual(response.json(), {**params, 'interval': interval})
            self.assertEqual(client.get('/api/market/options', params={'instrument_key': 'NSE_INDEX|India VIX'}).status_code, 422)
