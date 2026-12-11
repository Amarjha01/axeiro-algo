import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from src.features.paper.ledger import Ledger
from src.features.paper.routes import get_ledger, get_quote_service
from src.main import app

KEY = 'NSE_FO|11111'


class Feed:
    calls = 0
    session = 'open'
    status = 'ok'
    row_status = 'live'
    quote_age = 0
    bid, ask = 11, 12
    size, lot_size = 1000, 50
    expiry = '2099-12-31'
    returned_key = KEY

    async def option_quotes(self, keys):
        self.calls += 1
        assert keys == [KEY]
        now = datetime.now(UTC)
        return {'status': self.status, 'session_status': self.session, 'session_date': now.date().isoformat(),
                'quotes': [{'instrument_key': self.returned_key, 'symbol': 'INFY CE', 'side': 'CE', 'expiry': self.expiry,
                            'strike': 1500, 'lot_size': self.lot_size, 'status': self.row_status,
                            'bid': self.bid, 'ask': self.ask, 'bid_quantity': self.size, 'ask_quantity': self.size,
                            'quote_as_of': (now - timedelta(seconds=self.quote_age)).isoformat()}]}


class PaperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'paper.sqlite3'
        self.feed = Feed()
        app.dependency_overrides[get_ledger] = lambda: Ledger(self.path)
        app.dependency_overrides[get_quote_service] = lambda: self.feed
        self.addCleanup(app.dependency_overrides.pop, get_ledger)
        self.addCleanup(app.dependency_overrides.pop, get_quote_service)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def order(self, side='BUY', lots=1, order_id='order_001'):
        return self.client.post('/api/paper/orders', json={'instrument_key': KEY, 'side': side, 'lots': lots, 'client_order_id': order_id})

    def snapshot(self):
        response = self.client.get('/api/paper/portfolio')
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_buy_partial_sell_and_close(self):
        self.assertEqual(self.snapshot()['cash'], 100000)
        fill = self.order(lots=2)
        self.assertEqual(fill.status_code, 200, fill.text)
        self.assertEqual(fill.json()['trade']['price'], 12)
        self.assertEqual(fill.json()['portfolio']['cash'], 98800)
        self.assertEqual(fill.json()['portfolio']['positions'][0]['quantity'], 100)
        self.feed.bid, self.feed.ask = 14, 15
        sale = self.order('SELL', order_id='order_002').json()
        self.assertEqual(sale['trade']['price'], 14)
        self.assertEqual(sale['trade']['realized_pnl'], 100)
        self.assertEqual(sale['portfolio']['positions'][0]['lots'], 1)
        self.assertEqual(Ledger(self.path).portfolio(), sale['portfolio'])
        self.assertEqual(self.order('SELL', order_id='order_003').status_code, 200)
        self.assertEqual(self.snapshot()['positions'], [])
        self.assertEqual(self.snapshot()['cash'], 100200)

    def test_replay_fill_even_when_market_closed(self):
        first = self.order()
        self.assertEqual(first.status_code, 200)
        self.feed.session = 'closed'
        self.assertEqual(self.order().json(), first.json())
        self.assertEqual(self.feed.calls, 1)
        self.assertEqual(self.order(lots=2).status_code, 409)
        self.assertEqual(len(self.snapshot()['trades']), 1)

    def test_snapshot_rejections(self):
        for prop, value in [('session', 'pre_open'), ('session', 'halted'), ('row_status', 'stale'), ('quote_age', 60),
                            ('bid', 13), ('ask', None), ('size', 49), ('lot_size', None), ('expiry', '1999-01-01'),
                            ('returned_key', 'NSE_FO|99999')]:
            with self.subTest(prop=prop, value=value):
                default = getattr(self.feed, prop)
                setattr(self.feed, prop, value)
                self.assertEqual(self.order().status_code, 409)
                setattr(self.feed, prop, default)
        self.feed.status = 'needs_token'
        self.assertEqual(self.order().status_code, 503)
        self.assertEqual(self.snapshot()['trades'], [])

    def test_no_short_fractional_or_unfunded_order(self):
        self.assertEqual(self.order('SELL').status_code, 409)
        self.assertEqual(self.order(lots=1.5).status_code, 422)
        self.assertEqual(self.order(lots=101).status_code, 422)
        self.feed.ask = 5000
        self.assertEqual(self.order().status_code, 409)
        self.assertEqual(self.snapshot()['cash'], 100000)

    def test_weighted_cost_basis(self):
        self.assertEqual(self.order().status_code, 200)
        self.feed.bid, self.feed.ask = 13, 14
        self.assertEqual(self.order(order_id='order_002').status_code, 200)
        self.assertEqual(self.snapshot()['positions'][0]['average_price'], 13)
        self.feed.bid, self.feed.ask = 15, 16
        self.assertEqual(self.order('SELL', 2, 'order_003').status_code, 200)
        self.assertEqual(self.snapshot()['realized_pnl'], 200)

    def test_index_manual_exit_or_unsettled_after_cutoff(self):
        class IndexFeed(Feed):
            cutoff = datetime.now(UTC) + timedelta(hours=1)
            lot_size = 65

            async def option_quotes(self, keys):
                snapshot = await super().option_quotes(keys)
                snapshot['quotes'][0].update(symbol='NIFTY CE', expiry_cutoff_at=self.cutoff.isoformat())
                return snapshot

        self.feed = IndexFeed()
        fill = self.order(lots=2)
        self.assertEqual(fill.status_code, 200, fill.text)
        self.assertEqual(self.snapshot()['positions'][0]['expiry_cutoff_at'], self.feed.cutoff.isoformat())
        self.assertEqual(self.snapshot()['positions'][0]['quantity'], 130)
        exit = self.order('SELL', order_id='order_002')
        self.assertEqual(exit.status_code, 200)
        self.assertEqual(exit.json()['trade']['price'], 11)
        self.feed.cutoff = datetime.now(UTC) - timedelta(seconds=1)
        blocked = self.order('SELL', order_id='order_003')
        self.assertEqual(blocked.status_code, 409)
        self.assertIn('expiry cutoff', blocked.json()['detail'])
        self.assertEqual(self.snapshot()['positions'][0]['lots'], 1)
