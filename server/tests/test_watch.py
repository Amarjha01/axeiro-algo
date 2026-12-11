import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.features.backtest.engine import scan_session
from src.features.market.technical import IST
from src.features.watch import routes
from src.features.watch.service import Monitor, SEED, Store
from src.main import app
from test_backtest import session


def pack(bars):
    return [[b[k] for k in ('date','open','high','low','close','volume')] for b in bars]


class MonitorTests(unittest.IsolatedAsyncioTestCase):
    async def test_first_contact_dedup_and_read_closed_bars(self):
        with tempfile.TemporaryDirectory() as folder:
            store=Store(Path(folder)/'watch.sqlite3')
            item=store.config()['instruments'][0]
            self.assertEqual({i['symbol'] for i in store.config()['instruments']},
                             {'BHARTIARTL','ITC','M&M','RELIANCE','ICICIBANK'})
            store.save({'enabled':True,'instruments':[item]})
            self.assertEqual(store.config()['instruments'],[item])
            prior=session('2026-01-05',True)
            current=session('2026-01-06')
            def at(t):
                return datetime.fromisoformat('2026-01-06T'+t).replace(tzinfo=IST)
            class Broker:
                async def get(self,path):
                    if '/timings/' in path:
                        return {'data':[{'exchange':'NSE','start_time':at('09:15:00').isoformat(),'end_time':at('15:30:00').isoformat()}]}
                    if '/intraday/' in path:
                        return {'data':{'candles':pack(current)}}
                    return {'data':{'candles':pack(prior)}}
            mon=Monitor(store,Broker())
            await mon.once(at('09:24:59'))
            self.assertEqual(store.events(),[])
            await mon.once(at('09:25:14'))
            await mon.once(at('09:25:44'))
            row,=store.events()
            original,=scan_session(current[:2],prior)
            self.assertEqual(row['setup_id'],original['setup_id'])
            self.assertEqual(row['stage'],'building')
            await mon.once(at('09:30:15'))
            self.assertEqual([r['stage'] for r in store.events()], ['building','confirmed'])
            empty=Store(Path(folder)/'empty.sqlite3')
            empty.save(store.config())
            late=Monitor(empty,Broker())
            await late.once(at('09:30:15'))
            self.assertEqual([r['stage'] for r in empty.events()],['confirmed'])
            store.save({'enabled':False,'instruments':[item]})
            await mon.once(at('09:31:00'))
            self.assertEqual(mon.health['status'],'paused')


class WatchApiTests(unittest.TestCase):
    def test_seed_persist_and_max_five(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(routes,'monitor',Monitor(Store(Path(folder)/'watch.sqlite3'))),TestClient(app) as client:
            keys=list(SEED)
            self.assertEqual(len(client.get('/api/watch').json()['instruments']),5)
            self.assertEqual(client.put('/api/watch',json={'enabled':False,'keys':keys[:1]}).status_code,200)
            self.assertEqual(client.get('/api/watch').json()['instruments'][0]['instrument_key'],keys[0])
            self.assertFalse(client.get('/api/watch').json()['enabled'])
            self.assertEqual(client.put('/api/watch',json={'enabled':True,'keys':keys+[keys[0]]}).status_code,422)
            self.assertEqual(client.put('/api/watch',json={'enabled':True,'keys':[keys[0],keys[0]]}).status_code,422)
