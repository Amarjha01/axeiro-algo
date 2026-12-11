import unittest
from datetime import date, datetime, timedelta
from urllib.parse import unquote

from fastapi.testclient import TestClient

from src.features.backtest import routes
from src.features.backtest.engine import evaluate, prepare_sessions, scan_session, simulate_day
from src.features.market.instruments import NIFTY_50
from src.features.market.technical import IST
from src.main import app


def session(day, prior=False):
    t = datetime.fromisoformat(day+'T09:15:00').replace(tzinfo=IST)
    bars=[]
    for i in range(75):
        prices=(103,105,100,103) if prior else (103,105,102,104)
        if not prior:
            prices={1:(100.2,101.4,99.9,101.2),2:(101.2,102.2,100.4,101.8),
                    3:(101.9,106,101,104)}.get(i,prices)
        o,h,lo,c=prices
        bars.append({'date':(t+timedelta(minutes=i*5)).isoformat(),'open':o,'high':h,'low':lo,'close':c,'volume':1})
    return bars


def series(start,count):
    return [bar for i in range(count) for bar in session((start+timedelta(days=i)).isoformat(), i%2==0)]


class LevelsTests(unittest.TestCase):
    def setUp(self):
        self.prior=session('2026-01-05',True)
        self.day=session('2026-01-06')

    def test_build_before_confirmation_and_no_future_in_prefix(self):
        building,=scan_session(self.day[:2],self.prior)
        self.assertEqual((building['stage'],building['level'],building['confirmation_level']),('building',100,101.4))
        first,confirmed=scan_session(self.day[:3],self.prior)
        self.assertEqual(first,building)
        self.assertEqual((confirmed['stage'],confirmed['bar']),('confirmed',2))
        self.assertEqual(confirmed['setup_id'],building['setup_id'])
        self.assertEqual(scan_session(self.day[:1]+self.day[2:3],self.prior), [])

    def test_resistance_and_invalidation_first(self):
        def mirror(b):
            return {**b, 'open':210-b['open'],'high':210-b['low'],'low':210-b['high'],'close':210-b['close']}
        build,confirmed=scan_session(list(map(mirror,self.day[:3])),list(map(mirror,self.prior)))
        self.assertEqual((build['direction'],build['level'],confirmed['stage']),('resistance',110,'confirmed'))
        self.day[2]['low']=99.8
        self.assertEqual(scan_session(self.day[:3],self.prior)[-1]['stage'],'invalidated')

    def test_next_open_cost_and_conservative_same_bar(self):
        signals=scan_session(self.day[:3],self.prior)
        trade,=simulate_day(self.day,signals,10)
        self.assertEqual(trade['entry_at'],self.day[3]['date'])
        self.assertAlmostEqual(trade['gross_r'],1.5)
        self.assertAlmostEqual(trade['gross_r']-trade['cost_r'],trade['net_r'])
        free,=simulate_day(self.day,signals,0)
        self.assertEqual(free['entry_at'],trade['entry_at'])
        self.assertEqual(free['exit'],trade['exit'])
        self.assertAlmostEqual(free['net_r'],trade['gross_r'])
        self.day[3]['low']=99.7
        stop,=simulate_day(self.day,signals,0)
        self.assertEqual(stop['reason'],'Stop (first if both touched)')
        self.assertAlmostEqual(stop['net_r'],-1)

    def test_missing_session_and_required_sample(self):
        days,priors,missing=prepare_sessions(self.prior+self.day[:-1]+session('2026-01-07'))
        self.assertEqual((len(days),len(priors),missing),(2,0,1))
        self.assertEqual(evaluate(self.prior+self.day,4)['status'],'insufficient_history')

    def test_api_uses_fixed_rule_and_historical_chunks(self):
        class Broker:
            calls=[]
            async def get(self,path):
                self.calls.append(path)
                _,end,start=unquote(path).rsplit('/',2)
                start,end=date.fromisoformat(start),date.fromisoformat(end)
                return {'data':{'candles':[[b[k] for k in ('date','open','high','low','close','volume')]
                                           for b in series(start,(end-start).days+1)]}}
        broker=Broker()
        app.dependency_overrides[routes.get_broker]=lambda:broker
        self.addCleanup(app.dependency_overrides.pop,routes.get_broker)
        routes.cache.clear()
        self.addCleanup(routes.cache.clear)
        with TestClient(app) as client:
            params={'instrument_key':NIFTY_50,'days':140,'end_date':'2025-12-30'}
            reply=client.get('/api/backtest/levels',params=params)
            self.assertEqual(reply.status_code,200,reply.text)
            data=reply.json()
            self.assertEqual(data['status'],'ok')
            self.assertEqual(data['data_quality']['complete_sessions'],140)
            self.assertEqual(len(broker.calls),5)
            self.assertGreater(data['samples']['recent']['confirmed'],0)
            self.assertLess(data['samples']['earlier']['to'],data['samples']['recent']['from'])
            self.assertEqual(client.get('/api/backtest/levels',params={**params,'cost_bps':-1}).status_code,422)
