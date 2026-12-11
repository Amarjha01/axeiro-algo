"""Closed-bar, deterministic replay of two underlying-price hypotheses."""
from collections import defaultdict
from datetime import datetime, time, timedelta
from statistics import mean

TRAIN = 30
TEST = 15
MIN_COMPLETE = TRAIN + 3 * TEST
SETUPS = ('smc', 'bounce')
TARGETS = (1.5, 2.0)
MIN_TRAIN_TRADES = 5
MIN_OOS_TRADES = 20
MIN_HOLDOUT_TRADES = 5
OPEN = time(9, 15)
BAR = timedelta(minutes=5)


def prepare_sessions(candles):
    by_day = defaultdict(list)
    for bar in candles:
        dt = datetime.fromisoformat(bar['date'])
        if OPEN <= dt.time() < time(15, 30):
            by_day[dt.date()].append(bar)
    complete = {}
    for day, bars in sorted(by_day.items()):
        bars.sort(key=lambda bar: bar['date'])
        observed = [datetime.fromisoformat(bar['date']) for bar in bars]
        first = observed[0].replace(hour=9, minute=15, second=0, microsecond=0)
        if observed == [first + i * BAR for i in range(75)]:
            complete[day] = bars
    # Do not silently use a stale reference level if the observed prior day was partial.
    previous_by_day = {}
    preceding = None
    for day in sorted(by_day):
        if day in complete and preceding in complete and (day - preceding).days <= 7:
            previous_by_day[day] = complete[preceding]
        preceding = day
    return complete, previous_by_day, len(by_day) - len(complete)


def candidates(bars, reference, setup, direction):
    def hi(bar):
        return bar['high'] if direction == 1 else -bar['low']

    def lo(bar):
        return bar['low'] if direction == 1 else -bar['high']

    ceiling = None
    sweep_i = shift_i = None
    sweep_low = None
    last_pivot = None
    for i, bar in enumerate(bars[:-1]):
        if i >= 5:
            j = i - 3  # Two right-hand bars completed before this bar began.
            high = hi(bars[j])
            if all(high > hi(bars[x]) for x in (j-2, j-1, j+1, j+2)):
                last_pivot = high
        if i < 3 or i >= 69:  # no first three bars and no signals from 15:00 IST
            continue
        close, opened = direction * bar['close'], direction * bar['open']
        low, high = lo(bar), hi(bar)
        reclaimed = low <= reference < close
        if setup == 'bounce':
            if reclaimed:
                yield i, low, i, None, None
            continue
        if sweep_i is not None and (low < sweep_low or i - (shift_i if shift_i is not None else sweep_i) > 6):
            ceiling = sweep_i = shift_i = sweep_low = None
        if sweep_i is not None:
            if shift_i is None and close > ceiling > direction * bars[i-1]['close'] and high > low and close - opened >= 0.6 * (high - low):
                shift_i = i
            elif shift_i is not None and low <= ceiling < close:
                yield i, sweep_low, sweep_i, shift_i, ceiling
                ceiling = sweep_i = shift_i = sweep_low = None
                continue
        if sweep_i is None and reclaimed and low < reference and last_pivot is not None and close < last_pivot:
            sweep_i, sweep_low, ceiling = i, low, last_pivot


def regime(bars, signal, earlier):
    # Resample from only three-bar 15m groups already closed when the signal fires.
    closes = [bars[j]['close'] for j in range(2, signal + 1, 3)]
    if earlier is None or len(closes) < 4:
        return 'Unclassified'
    intraday = closes[-1] - closes[-4]
    daily = earlier[0] - earlier[1]
    return 'Uptrend' if min(intraday, daily) > 0 else 'Downtrend' if max(intraday, daily) < 0 else 'Mixed'


def replay_day(bars, prior, setup, multiple, cost_bps, earlier):
    signals = sorted(
        (i, side, stop, sweep, shift, structure, reference)
        for side, reference in ((1, min(b['low'] for b in prior)), (-1, -max(b['high'] for b in prior)))
        for i, stop, sweep, shift, structure in candidates(bars, reference, setup, side)
    )
    trades = []
    busy_until = -1
    for i, side, stop, sweep, shift, structure, reference in signals:
        # Do not enter on the same candle that triggered the signal. Also skip
        # conflicting long/short signals on the same outside candle.
        if i <= busy_until or sum(s[0] == i for s in signals) > 1:
            continue
        start = i + 1
        entry = bars[start]['open'] * side
        risk = entry - stop
        if risk < max(abs(entry) * .0001, .01):
            continue
        target = entry + risk * multiple
        exit_i = len(bars) - 1
        exit_at = side * bars[exit_i]['close']
        reason = 'Session close'
        for j in range(start, len(bars)):
            b = bars[j]
            opened = side * b['open']
            low, high = (b['low'], b['high']) if side == 1 else (-b['high'], -b['low'])
            # First order the known opening event, then use a conservative
            # stop-first assumption if OHLC cannot resolve the intrabar path.
            if opened <= stop:
                exit_i, exit_at, reason = j, opened, 'Gap through stop'
                break
            if opened >= target:
                exit_i, exit_at, reason = j, target, 'Target'
                break
            if low <= stop:
                exit_i, exit_at, reason = j, stop, 'Stop (first if both touched)' if high >= target else 'Stop'
                break
            if high >= target:
                exit_i, exit_at, reason = j, target, 'Target'
                break
        busy_until = exit_i
        # Keep the gross and net result for the same frozen fills. Re-running
        # at another cost can change training's choice of target and the trades.
        gross = exit_at - entry
        costs = (abs(entry) + abs(exit_at)) * cost_bps / 10000
        time_of = lambda j: bars[j]['date'] if j is not None else None
        trades.append({
            'side': 'Long' if side == 1 else 'Short', 'signal_at': time_of(i), 'entry_at': time_of(start),
            'exit_bar_at': time_of(exit_i), 'sweep_at': time_of(sweep) if shift is not None else None,
            'shift_at': time_of(shift), 'structure': structure * side if structure is not None else None,
            'reference': reference * side, 'entry': entry * side, 'stop': stop * side,
            'target': round(target * side, 6), 'exit': round(exit_at * side, 6), 'reason': reason,
            'risk_points': round(risk, 6), 'gross_points': round(gross, 6),
            'cost_points': round(costs, 6), 'net_points': round(gross - costs, 6),
            'gross_r': round(gross / risk, 6), 'cost_r': round(costs / risk, 6), 'net_r': round((gross - costs) / risk, 6),
            'regime': regime(bars, i, earlier),
            'replay': bars[max(0, sweep - 5): min(len(bars), exit_i + 3)],
        })
    return trades


def stats(trades):
    values = [t['net_r'] for t in trades]
    equity = peak = drawdown = 0
    for value in values:
        equity += value
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    return {'trades': len(values), 'avg_r': round(mean(values), 4) if values else None,
            'gross_r': round(sum(t['gross_r'] for t in trades), 4),
            'cost_r': round(sum(t['cost_r'] for t in trades), 4),
            'win_pct': round(100 * sum(v > 0 for v in values) / len(values), 2) if values else None,
            'net_r': round(equity, 4), 'drawdown_r': round(drawdown, 4)}


def evaluate(candles, cost_bps):
    sessions, priors, incomplete = prepare_sessions(candles)
    days = list(sessions)
    quality = {'complete_sessions': len(days), 'partial_sessions_excluded': incomplete,
               'sessions_without_prior': len(days) - len(priors),
               'first_session': str(days[0]) if days else None, 'last_session': str(days[-1]) if days else None}
    if len(days) < MIN_COMPLETE:
        return {'status': 'insufficient_history', 'data_quality': quality,
                'message': f'At least {MIN_COMPLETE} complete sessions are needed for validation and holdout.'}
    # The latest 15 sessions are never used to choose the target or the
    # preferred setup. Parameters are reselected before each earlier fold.
    holdout = len(days) - TEST
    split_at = list(range(holdout - ((holdout - TRAIN) // TEST) * TEST, holdout, TEST)) + [holdout]
    by_setup = {}
    for setup in SETUPS:
        cache = {}
        for multiple in TARGETS:
            for n, day in enumerate(days):
                earlier = (sessions[days[n-1]][-1]['close'], sessions[days[n-6]][-1]['close']) if n >= 6 else None
                cache[day, multiple] = replay_day(sessions[day], priors[day], setup, multiple, cost_bps, earlier) if day in priors else []
        trials, validation, final = [], [], []
        for start in split_at:
            train = days[start-TRAIN:start]
            test = days[start:start+TEST]
            scores = {target: stats([t for day in train for t in cache[day, target]]) for target in TARGETS}
            qualified = [target for target, s in scores.items() if s['trades'] >= MIN_TRAIN_TRADES]
            multiple = max(qualified, key=lambda target: (scores[target]['avg_r'], -target)) if qualified else TARGETS[0]
            tagged = 'holdout' if start == holdout else 'validation'
            result = [{**t, 'phase': tagged, 'target_multiple': multiple} for day in test for t in cache[day, multiple]]
            (final if tagged == 'holdout' else validation).extend(result)
            trials.append({'phase': tagged, 'train_from': str(train[0]), 'train_to': str(train[-1]),
                           'from': str(test[0]), 'to': str(test[-1]), 'target_multiple': multiple,
                           'training_fallback': not qualified, **stats(result)})
        combined = validation + final
        by_setup[setup] = {
            'validation': stats(validation), 'holdout': stats(final), 'folds': trials, 'trades': combined,
            'regimes': {label: stats([t for t in validation if t['regime'] == label])
                        for label in ('Uptrend', 'Downtrend', 'Mixed', 'Unclassified')},
        }
    eligible = [name for name, row in by_setup.items() if row['validation']['trades'] >= MIN_OOS_TRADES and row['validation']['net_r'] > 0
                and sum(f['net_r'] > 0 for f in row['folds'][:-1]) * 2 > len(row['folds']) - 1]
    leader = max(eligible, key=lambda name: by_setup[name]['validation']['avg_r']) if eligible else None
    confirmation = by_setup[leader]['holdout'] if leader else None
    winner = leader if confirmation and confirmation['trades'] >= MIN_HOLDOUT_TRADES and confirmation['net_r'] > 0 else None
    return {'status': 'ok', 'data_quality': quality, 'strategies': by_setup, 'validation_leader': leader, 'passed': winner}
