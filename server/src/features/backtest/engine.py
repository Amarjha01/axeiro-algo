"""One shared detector for support/resistance alerts and candle replay."""
from collections import defaultdict
from datetime import datetime, time, timedelta
from statistics import mean

BAR = timedelta(minutes=5)
OPEN, CLOSE = time(9, 15), time(15, 30)
ZONE = .001
CONFIRM_BARS = 3
TARGET_R = 1.5


def slots(bars):
    out = []
    for bar in bars:
        clock = datetime.fromisoformat(bar['date']).time()
        if OPEN <= clock < CLOSE and clock.minute % 5 == 0 and not (clock.second or clock.microsecond):
            out.append(bar)
    return sorted(out, key=lambda b: b['date'])


def continuous(bars):
    """Require a complete prefix from 09:15; don't bridge a missing candle."""
    bars = slots(bars)
    if not bars:
        return []
    start = datetime.fromisoformat(bars[0]['date']).replace(hour=9, minute=15)
    for i, bar in enumerate(bars):
        if datetime.fromisoformat(bar['date']) != start + i * BAR:
            return bars[:i]
    return bars


def prepare_sessions(candles):
    grouped = defaultdict(list)
    for bar in slots(candles):
        grouped[bar['date'][:10]].append(bar)
    complete, previous = {}, {}
    last = None
    for day, bars in sorted(grouped.items()):
        if len(bars) == 75 and len(continuous(bars)) == 75:
            complete[day] = bars
            if last in complete and (datetime.fromisoformat(day) - datetime.fromisoformat(last)).days <= 7:
                previous[day] = complete[last]
        last = day
    return complete, previous, len(grouped) - len(complete)


def preceding_session(history, day):
    # Fail closed when the most recent date actually observed is partial.
    by_day = defaultdict(list)
    for bar in slots(history):
        if bar['date'][:10] < day:
            by_day[bar['date'][:10]].append(bar)
    if not by_day:
        return []
    last = max(by_day)
    prior = continuous(by_day[last])
    if len(prior) != 75 or (datetime.fromisoformat(day) - datetime.fromisoformat(last)).days > 7:
        return []
    return prior


def fifteen(bars):
    return [(max(b['high'] for b in bars[i:i+3]), min(b['low'] for b in bars[i:i+3]))
            for i in range(0, len(bars)-2, 3)]


def pivots(context):
    highs, lows = [], []
    for i in range(2, len(context)-2):
        nearby = context[i-2:i] + context[i+1:i+3]
        h, low = context[i]
        if all(h > other[0] for other in nearby):
            highs.append(h)
        if all(low < other[1] for other in nearby):
            lows.append(low)
    return highs, lows


def scan_session(current, prior):
    """Both callers provide closed 5m candles only. Return events in time order."""
    current = continuous(current)
    if len(prior) != 75 or not current:
        return []
    prev_high = max(b['high'] for b in prior)
    prev_low = min(b['low'] for b in prior)
    prior_context = fifteen(prior)
    events, pending, last_build = [], {}, {}
    for i, bar in enumerate(current):
        # A level must be known before the rejection candle opened.
        highs, lows = pivots(prior_context + fifteen(current[:i]))
        close_at = (datetime.fromisoformat(bar['date']) + BAR).isoformat()
        previous_close = current[i-1]['close'] if i else prior[-1]['close']
        for side, levels in ((1, [(prev_low, 'Previous session low')]+[(p,'15m swing low') for p in lows]),
                             (-1, [(prev_high, 'Previous session high')]+[(p,'15m swing high') for p in highs])):
            close, opened = side*bar['close'], side*bar['open']
            extreme = bar['low'] if side == 1 else -bar['high']
            if side in pending:
                seed, built = pending[side]
                if i-built > CONFIRM_BARS:
                    del pending[side]
                    events.append({**seed, 'stage':'expired','bar':i,'at':close_at})
                elif extreme <= side*seed['invalidation']:
                    del pending[side]
                    events.append({**seed,'stage':'invalidated','bar':i,'at':close_at})
                    continue
                elif close > side*seed['confirmation_level']:
                    del pending[side]
                    events.append({**seed, 'stage':'confirmed','bar':i,'at':close_at,'confirmed_price':bar['close']})
                    continue
                else:
                    continue
            # Start no later than 15:05 IST, leaving three candles for confirmation.
            if i < 1 or i > 70 or i-last_build.get(side,-99) < 6 or close <= opened:
                continue
            matches = []
            for price, basis in levels:
                level, tol = side*price, price*ZONE
                if extreme <= level+tol and extreme >= level-2*tol and close >= level and side*previous_close >= level:
                    matches.append((abs(extreme-level), price, basis))
            if not matches:
                continue
            _, level, basis = min(matches, key=lambda item:item[0])
            signal = {'setup_id':f'{bar["date"]}:{side}', 'stage':'building', 'direction':'support' if side==1 else 'resistance',
                      'side': side, 'bar':i, 'at':close_at, 'level':level, 'level_basis':basis,
                      'confirmation_level':bar['high'] if side==1 else bar['low'], 'invalidation':side*extreme}
            events.append(signal)
            pending[side] = (signal, i)
            last_build[side] = i
    return events


def simulate_day(bars, signals, bps):
    trades = []
    busy = -1
    for s in signals:
        first = s['bar']+1
        if s['stage']!='confirmed' or first >= len(bars) or first <= busy:
            continue
        side = s['side']
        entry, stop = side*bars[first]['open'], side*s['invalidation']
        risk = entry-stop
        confirmed = side*s['confirmed_price']
        if risk < max(.01, abs(entry)*.00025) or entry-confirmed > .5*(confirmed-stop):
            continue
        target = entry + TARGET_R*risk
        end = len(bars)-1
        exit_price, reason = side*bars[end]['close'], 'Session close'
        for i in range(first, len(bars)):
            bar = bars[i]
            o = side*bar['open']
            lo,hi = (bar['low'],bar['high']) if side==1 else (-bar['high'],-bar['low'])
            if o <= stop:
                end,exit_price,reason = i,o,'Gap through stop'
                break
            if o >= target:
                end,exit_price,reason = i,target,'Target'
                break
            if lo <= stop:
                end,exit_price,reason = i,stop,'Stop (first if both touched)' if hi>=target else 'Stop'
                break
            if hi >= target:
                end,exit_price,reason = i,target,'Target'
                break
        busy = end
        cost = (abs(entry)+abs(exit_price))*bps/10000
        gross = exit_price-entry
        trades.append({**s, 'entry_at':bars[first]['date'], 'exit_bar_at':bars[end]['date'],
                       'entry':side*entry,'stop':side*stop,'target':side*target,'exit':side*exit_price,
                       'risk_points':risk,'gross_points':gross,'cost_points':cost,'net_points':gross-cost,
                       'gross_r':gross/risk,'cost_r':cost/risk,'net_r':(gross-cost)/risk,
                       'reason':reason,'replay':bars[max(0, s['bar']-10):min(len(bars),end+3)]})
    return trades


def stats(trades):
    gross, cost = sum(t['gross_r'] for t in trades), sum(t['cost_r'] for t in trades)
    net = peak = drawdown = 0
    for row in trades:
        net += row['net_r']
        peak = max(peak, net)
        drawdown = max(drawdown, peak-net)
    return {'trades':len(trades),'gross_r':round(gross,4),'cost_r':round(cost,4),'net_r':round(net,4),
            'avg_r':round(mean(t['net_r'] for t in trades),4) if trades else None,
            'win_pct':round(100*sum(t['net_r']>0 for t in trades)/len(trades),2) if trades else None,
            'drawdown_r':round(drawdown,4)}


def evaluate(candles, cost_bps):
    complete, previous, partial = prepare_sessions(candles)
    tested = list(previous)
    quality = {'complete_sessions':len(complete),'partial_sessions_excluded':partial,
               'sessions_without_prior':len(complete)-len(tested),'first_session':tested[0] if tested else None,
               'last_session':tested[-1] if tested else None}
    if len(tested)<20:
        return {'status':'insufficient_history','data_quality':quality,'message':'At least 20 usable regular sessions are required.'}
    # Fixed strategy rules, no tuning on either segment. Reserve latest 15 sessions as a separate check.
    groups = {}
    trades = []
    for name, days in (('earlier',tested[:-15]),('recent',tested[-15:])):
        building = confirmed = 0
        batch = []
        for day in days:
            bars = complete[day]
            signals = scan_session(bars,previous[day])
            building += sum(s['stage']=='building' for s in signals)
            confirmed += sum(s['stage']=='confirmed' for s in signals)
            batch.extend(simulate_day(bars,signals,cost_bps))
        groups[name] = {'from':days[0],'to':days[-1],'building':building,'confirmed':confirmed,**stats(batch)}
        trades.extend([{**t,'sample':name} for t in batch])
    return {'status':'ok','data_quality':quality,'samples':groups,'all':stats(trades),'trades':trades}
