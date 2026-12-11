import unittest
from datetime import date, datetime, timedelta
from urllib.parse import unquote

from fastapi.testclient import TestClient

from src.features.backtest import routes
from src.features.backtest.engine import candidates, evaluate, prepare_sessions, replay_day
from src.features.market.instruments import NIFTY_50
from src.features.market.technical import IST
from src.features.market.upstox import MarketDataError
from src.main import app


def session(day):
    start = datetime.fromisoformat(day + 'T09:15:00').replace(tzinfo=IST)
    prices = [(103,104,102,103), (103,104,102,103), (103,107,102,104), (104,105,102,103),
              (103,104,101,102), (102,103,99,101), (101,109,100,108), (108,109,106,108),
              (108,130,100,110)]
    rows = []
    for i, (o,h,l,c) in enumerate(prices + [(110,111,109,110)] * (75-len(prices))):
        rows.append({'date': (start+timedelta(minutes=5*i)).isoformat(), 'open':o,'high':h,'low':l,'close':c,'volume':1})
    return rows


def series(start, count):
    data = []
    for i in range(count):
        day = (start + timedelta(days=i)).isoformat()
        data.extend(session(day))
    return data


class StrategyLabTests(unittest.TestCase):
    def test_smc_requires_retest_and_same_bar_cannot_fill(self):
        bars = session('2026-01-06')
        smc = list(candidates(bars, 100, 'smc', 1))
        self.assertEqual(smc[0], (7, 99, 5, 6, 107))
        self.assertEqual(list(candidates(bars[:8], 100, 'smc', 1)), [])
        prior = [{'low':100,'high':200}]
        bounce = replay_day(bars, prior, 'bounce', 2, 0, None)[0]
        smc = replay_day(bars, prior, 'smc', 2, 0, None)[0]
        self.assertEqual(smc['signal_at'], bars[7]['date'])
        self.assertEqual(smc['entry_at'], bars[8]['date'])
        self.assertEqual(smc['entry'], 108)
        self.assertEqual(bounce['entry_at'], bars[6]['date'])
        self.assertLess(replay_day(bars, prior, 'smc', 2, 4, None)[0]['net_r'], smc['net_r'])
        modified = [dict(b) for b in bars]
        modified[8]['low'] = 98
        loss = replay_day(modified, prior, 'smc', 2, 0, None)[0]
        self.assertEqual((loss['exit'],loss['reason'],loss['net_r']), (99, 'Stop (first if both touched)', -1))

    def test_bearish_mirrors_long(self):
        bars = [{**b, 'high': 300-b['low'], 'low': 300-b['high'],
                 'open': 300-b['open'], 'close': 300-b['close']} for b in session('2026-01-06')]
        trade = replay_day(bars, [{'low':100,'high':200}], 'smc', 2, 0, None)[0]
        self.assertEqual((trade['side'],trade['reference'],trade['entry'],trade['target']), ('Short',200,192,174))

    def test_incomplete_not_used_for_previous_session(self):
        days, priors, missing = prepare_sessions(session('2026-01-05') + session('2026-01-06')[:-1] + session('2026-01-07'))
        self.assertEqual((len(days),len(priors),missing), (2,0,1))

    def test_parameter_choices_never_use_holdout(self):
        candles = series(date(2026,1,1), 80)
        first = evaluate(candles, 4)
        edited = [dict(b) for b in candles]
        for b in edited[-15*75:]:
            b.update(open=90, high=91, low=89, close=90)
        second = evaluate(edited, 4)
        self.assertEqual(first['status'], 'ok')
        self.assertEqual(first['validation_leader'], second['validation_leader'])
        for setup, row in first['strategies'].items():
            self.assertEqual(row['validation'], second['strategies'][setup]['validation'])
            for a,b in zip(row['folds'],second['strategies'][setup]['folds']):
                self.assertLess(a['train_to'],a['from'])
                self.assertEqual(a['target_multiple'],b['target_multiple'])
        self.assertEqual(first['passed'], 'bounce')
        self.assertIsNone(second['passed'])

    def test_api_paginates_and_returns_honest_status(self):
        class Broker:
            calls = []

            async def get(self, path):
                self.calls.append(path)
                _, end, start = unquote(path).rsplit('/',2)
                first, last = date.fromisoformat(start),date.fromisoformat(end)
                return {'data':{'candles':[[b[k] for k in ('date','open','high','low','close','volume')]
                                          for b in series(first,(last-first).days+1)]}}

        broker = Broker()
        app.dependency_overrides[routes.get_broker] = lambda: broker
        self.addCleanup(app.dependency_overrides.pop, routes.get_broker)
        routes.cache.clear()
        self.addCleanup(routes.cache.clear)
        with TestClient(app) as client:
            p = {'instrument_key':NIFTY_50, 'days':140, 'cost_bps':5, 'end_date':'2025-12-30'}
            r = client.get('/api/backtest/compare',params=p)
            self.assertEqual(r.status_code,200,r.text)
            data=r.json()
            self.assertEqual((data['status'],data['cost_bps_per_side']), ('ok',5))
            self.assertEqual(data['data_quality']['complete_sessions'],140)
            self.assertEqual(len(broker.calls),5)
            self.assertEqual(client.get('/api/backtest/compare',params={**p,'cost_bps':6}).json()['cost_bps_per_side'],6)
            self.assertEqual(len(broker.calls),5)
            self.assertEqual(client.get('/api/backtest/compare',params={**p,'cost_bps':-1}).status_code,422)
            self.assertEqual(client.get('/api/backtest/compare',params={**p,'instrument_key':'NSE_FO|12345'}).status_code,422)
            self.assertEqual(client.get('/api/backtest/compare',params={**p,'end_date':'2099-01-01'}).json()['status'],'invalid_dates')

            async def no_token(path):
                raise MarketDataError('needs_token','Token required.')

            broker.get = no_token
            self.assertEqual(client.get('/api/backtest/compare',params={**p,'end_date':'2025-12-29'}).json()['status'],'needs_token')
