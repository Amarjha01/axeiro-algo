import asyncio
import json
import logging
import os
import sqlite3
from contextlib import closing
from datetime import datetime, time, timedelta
from pathlib import Path
from time import monotonic
from urllib.parse import quote

from src.features.backtest.engine import BAR, continuous, preceding_session, scan_session
from src.features.backtest.routes import historical
from src.features.market.technical import IST, cash_windows, clean_candles
from src.features.market.upstox import MarketDataError, UpstoxClient

SEED = {
    'NSE_EQ|INE397D01024':'BHARTIARTL', 'NSE_EQ|INE154A01025':'ITC', 'NSE_EQ|INE101A01026':'M&M',
    'NSE_EQ|INE002A01018':'RELIANCE', 'NSE_EQ|INE090A01021':'ICICIBANK',
}
POLL = 25
ALERT_AGE = timedelta(seconds=150)
DB = Path(__file__).resolve().parents[3] / 'data' / 'watch.sqlite3'
log = logging.getLogger(__name__)


class Store:
    def __init__(self, path=None):
        self.path = Path(path or os.getenv('AXEIRO_WATCH_DB') or DB)

    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=3)
        conn.execute('CREATE TABLE IF NOT EXISTS watch_config (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)')
        conn.execute('CREATE TABLE IF NOT EXISTS watch_events (id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT UNIQUE NOT NULL, at TEXT NOT NULL, payload TEXT NOT NULL)')
        conn.commit()
        return conn

    def config(self):
        with closing(self.connect()) as conn:
            row = conn.execute('SELECT payload FROM watch_config WHERE id=1').fetchone()
        return json.loads(row[0]) if row else {'enabled':True,'instruments':[
            {'instrument_key':key,'symbol':name} for key,name in SEED.items()]}

    def save(self, cfg):
        with closing(self.connect()) as conn, conn:
            conn.execute('INSERT OR REPLACE INTO watch_config VALUES (1,?)',(json.dumps(cfg),))

    def ingest(self, events):
        if not events:
            return
        with closing(self.connect()) as conn, conn:
            conn.executemany('INSERT OR IGNORE INTO watch_events (uid,at,payload) VALUES (?,?,?)',
                [(f'{e["instrument_key"]}:{e["setup_id"]}:{e["stage"]}',e['at'],json.dumps(e)) for e in events])
            conn.execute('DELETE FROM watch_events WHERE id < (SELECT id FROM watch_events ORDER BY id DESC LIMIT 1 OFFSET 500)')

    def events(self, after=None):
        with closing(self.connect()) as conn:
            if after is None:
                rows = reversed(conn.execute('SELECT id,payload FROM watch_events ORDER BY id DESC LIMIT 40').fetchall())
            else:
                rows = conn.execute('SELECT id,payload FROM watch_events WHERE id>? ORDER BY id LIMIT 60',(after,)).fetchall()
            return [{**json.loads(payload),'id':rowid} for rowid,payload in rows]


class Monitor:
    def __init__(self, store=None, client=None):
        self.store = store or Store()
        self.client = client or UpstoxClient()
        self.schedule = None
        self.prior = {}
        self.health = {'status':'starting','instruments':{},'checked_at':None}
        self.changed = asyncio.Event()

    async def windows(self, now):
        day = now.date()
        if self.schedule and self.schedule[0] == day and self.schedule[1] > monotonic():
            return self.schedule[2]
        data = (await self.client.get(f'/v2/market/timings/{day}')).get('data')
        if not isinstance(data,list):
            raise MarketDataError('unavailable','NSE session schedule could not be verified.')
        intervals = cash_windows(data,day)
        cutoff = datetime.combine(day,time(15,30),IST)
        windows = [(a,min(b,cutoff)) for a,b in intervals if a < min(b,cutoff)]
        self.schedule = (day,monotonic()+300,windows)
        return windows

    async def instrument(self, item, now, opens, closes):
        key = item['instrument_key']
        day = now.date().isoformat()
        try:
            cache_key = key, day
            data = (await self.client.get(f'/v3/historical-candle/intraday/{quote(key,safe="")}/minutes/5')).get('data')
            if not isinstance(data,dict) or not isinstance(data.get('candles'),list):
                raise MarketDataError('unavailable','Intraday candles could not be read.')
            candles = clean_candles(data['candles'])
            current = continuous([b for b in candles if b['date'][:10]==day and
                                  opens <= datetime.fromisoformat(b['date']) and
                                  datetime.fromisoformat(b['date'])+BAR <= min(now,closes)])
            if not current:
                return ('warming up' if now-opens < BAR+ALERT_AGE else 'No closed bars / data gap'),None,[]
            last = datetime.fromisoformat(current[-1]['date'])+BAR
            if now-last > BAR+ALERT_AGE:
                return 'Stale or missing 5m candles', last.isoformat(), []
            if cache_key not in self.prior:
                prev = await historical(self.client,key,now.date()-timedelta(days=1),8)
                previous = preceding_session(prev,day)
                if not previous:
                    return 'Previous full session unavailable',last.isoformat(),[]
                self.prior[cache_key] = previous
            prior = self.prior[cache_key]
            events = scan_session(current,prior)
            # Never send a stale catch-up or notify a setup that already resolved.
            live_pending = {}
            for event in events:
                if event['stage']=='building':
                    live_pending[event['setup_id']] = event
                else:
                    live_pending.pop(event['setup_id'],None)
            found = [{**e,**item} for e in events if e['stage'] in ('building','confirmed','expired','invalidated')
                     and (0 <= (now-datetime.fromisoformat(e['at'])).total_seconds() <= ALERT_AGE.total_seconds())
                     and (e['stage']!='building' or e['setup_id'] in live_pending)]
            return 'Watching',last.isoformat(),found
        except MarketDataError as exc:
            return ('Upstox token required or rejected' if exc.status=='needs_token' else exc.message),None,[]

    async def once(self, now=None):
        now = now or datetime.now(IST)
        cfg = self.store.config()
        states = {}
        health = {'status':'paused','checked_at':now.isoformat(),'instruments':states}
        self.health = health
        if not cfg['enabled'] or not cfg['instruments']:
            return
        if not time(9,15) <= now.time() < time(15,30,45):
            health['status']='market closed'
            return
        self.prior = {k:v for k,v in self.prior.items() if k[1]==now.date().isoformat() and k[0] in
                      {row['instrument_key'] for row in cfg['instruments']}}
        windows = await self.windows(now)
        current = next(((a,b) for a,b in windows if a<=now<b+timedelta(seconds=45)),None)
        if not current:
            health['status']='market closed'
            return
        outputs = await asyncio.gather(*(self.instrument(item,now,*current) for item in cfg['instruments']))
        # If the watchlist was paused/edited during the data request, discard stale work.
        newest = self.store.config()
        if not newest['enabled']:
            return
        allowed = {row['instrument_key'] for row in newest['instruments']}
        for item,(status,last,events) in zip(cfg['instruments'],outputs):
            key=item['instrument_key']
            if key in allowed:
                states[key]={'status':status,'last_candle_close':last}
                self.store.ingest(events)
        health['status'] = 'watching' if any(s['status']=='Watching' for s in states.values()) else 'waiting for data'
        if any(s['status']!='Watching' for s in states.values()) and health['status']=='watching':
            health['status']='partially watching'

    async def run(self):
        self.changed = asyncio.Event()
        while True:
            self.changed.clear()
            try:
                await self.once()
            except MarketDataError as exc:
                self.health = {'status':exc.message,'instruments':{},'checked_at':datetime.now(IST).isoformat()}
            except Exception:
                log.warning('Support/resistance scan failed; the monitor will retry.')
                self.health = {'status':'Scan failed; retrying','instruments':{},'checked_at':datetime.now(IST).isoformat()}
            try:
                await asyncio.wait_for(self.changed.wait(),POLL)
            except TimeoutError:
                pass
