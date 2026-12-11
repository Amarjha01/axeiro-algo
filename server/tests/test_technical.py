from datetime import datetime
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from src.features.market import routes
from src.features.market.service import MarketService
from src.features.market.technical import IST, candle_patterns, split_today, swing_levels
from src.main import app

KEY = 'NSE_EQ|INE009A01021'
DAY = '2026-12-11'


def at(hm, day=DAY):
    return datetime.fromisoformat(f'{day}T{hm}:00+05:30')


def row(hm, o, h, low, c, day=DAY):
    return [at(hm, day).isoformat(), o, h, low, c, 100, 0]


class Broker:
    def __init__(self):
        self.paths = []

    async def get(self, path, params=None):
        self.paths.append(path)
        if '/market/timings/' in path:
            return {'data': [{'exchange':'NSE','start_time':int(at('09:00').timestamp()*1000),
                              'end_time':int(at('15:30').timestamp()*1000)}]}
        if '/intraday/' in path:
            values = [row('09:30', 98, 112, 97, 111), row('09:15', 100, 103, 97, 99)]
            if path.endswith('/days/1'):
                values = [row('00:00', 100, 103, 97, 100)]
        else:
            values = [row('15:00',100,103,98,101,'2026-12-10'),row('15:00',99,102,98,100,'2026-12-09')]
        return {'data': {'candles': values}}


class FixedTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return at('09:35').astimezone(tz or IST)


class TechnicalTests(unittest.TestCase):
    def test_timeframes_and_forming_pattern(self):
        service = MarketService()
        service.upstox = Broker()
        with TestClient(app) as client, patch.object(routes, 'market_service', service), patch('src.features.market.service.datetime', FixedTime):
            def get(tf):
                return client.get('/api/market/technical', params={'instrument_key':KEY, 'interval':tf})
            data = get('15m').json()
            self.assertEqual(data['interval'],'15m')
            self.assertEqual(data['as_of'],at('09:15').isoformat())
            self.assertEqual(data['forming_candle']['date'],at('09:30').isoformat())
            self.assertEqual(data['indicators']['close'],99)
            self.assertEqual(data['forming_patterns'][0]['name'],'Bullish engulfing')
            self.assertTrue(all(p['date'] != at('09:30').isoformat() for p in data['patterns']))
            self.assertEqual(get('15m').json(),data)
            self.assertEqual(len(service.upstox.paths),3)
            self.assertIsNone(get('5m').json()['forming_candle'])
            self.assertIn('/minutes/5', service.upstox.paths[-1])
            self.assertEqual(get('1d').json()['forming_candle']['date'],DAY)
            self.assertEqual(get('30m').status_code,422)

    def test_daily_close_grace_and_pivots(self):
        windows = [(at('09:15'),at('15:30'))]
        rows=[row('00:00',100,102,98,100)]
        self.assertIsNotNone(split_today(rows,windows,at('15:40'),'1d')[1])
        self.assertEqual(len(split_today(rows,windows,at('15:46'),'1d')[0]),1)
        candles = [dict(date=f'2026-12-{n:02d}',open=100,high=108,low=low,close=103,volume=100)
                   for n,low in enumerate((99,98,94,100,96,98), start=6)]
        self.assertEqual(swing_levels(candles)['support'],[{'price':94,'touches':1}])
        candles[-1]['open'] = 103
        self.assertEqual(candle_patterns(candles,'1d')[-1]['name'],'Doji')
