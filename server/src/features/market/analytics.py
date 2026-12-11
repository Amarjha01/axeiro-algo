from datetime import datetime
from math import erf, exp, isfinite, log, sqrt
from statistics import mean


def number(value):
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if isfinite(parsed) else None


def positive(value):
    parsed = number(value)
    return parsed if parsed is not None and parsed > 0 else None


def daily_candles(rows, before):
    """Quote data is not modified; only completed sessions and valid rows are used."""
    by_day = {}
    for row in rows:
        try:
            day = datetime.fromisoformat(row[0]).date()
            o, h, low, c, v = map(number, row[1:6])
        except (ValueError, IndexError, TypeError):
            continue
        if day >= before or any(x is None for x in (o, h, low, c, v)):
            continue
        if low <= 0 or v < 0 or not (low <= min(o, c) <= max(o, c) <= h):
            continue
        by_day[day] = {"date": day.isoformat(), "open": o, "high": h, "low": low, "close": c, "volume": v}
    return [by_day[day] for day in sorted(by_day)]


def wilder_rsi(closes, period=14):
    if len(closes) <= period:
        return None
    moves = [b - a for a, b in zip(closes, closes[1:])]
    gains, losses = [max(d, 0) for d in moves], [max(-d, 0) for d in moves]
    gain, loss = mean(gains[:period]), mean(losses[:period])
    for up, down in zip(gains[period:], losses[period:]):
        gain = (gain * (period - 1) + up) / period
        loss = (loss * (period - 1) + down) / period
    if loss == 0:
        return 100.0 if gain else 50.0
    return 100 - 100 / (1 + gain / loss)


def indicators(candles):
    closes = [row["close"] for row in candles]
    sma20 = mean(closes[-20:]) if len(closes) >= 20 else None
    sma50 = mean(closes[-50:]) if len(closes) >= 50 else None
    trend = None
    if sma20 is not None and sma50 is not None:
        trend = "bullish" if closes[-1] > sma20 > sma50 else "bearish" if closes[-1] < sma20 < sma50 else "mixed"
    base_volume = mean(row["volume"] for row in candles[-21:-1]) if len(candles) >= 21 else None
    fields = {
        "close": closes[-1],
        "change_pct": (closes[-1] / closes[-2] - 1) * 100 if len(closes) > 1 else None,
        "sma20": sma20, "sma50": sma50, "rsi14": wilder_rsi(closes),
        "support20": min(row["low"] for row in candles[-20:]) if len(candles) >= 20 else None,
        "resistance20": max(row["high"] for row in candles[-20:]) if len(candles) >= 20 else None,
        "volume_ratio20": candles[-1]["volume"] / base_volume if base_volume else None,
    }
    return {**{key: round(value, 4) if value is not None else None for key, value in fields.items()}, "trend": trend}


def option_value(spot, strike, years, rate, volatility, side):
    """European Black–Scholes premium per share, no dividends assumed."""
    v = volatility * sqrt(years)
    d1 = (log(spot / strike) + rate * years) / v + v / 2
    d2 = d1 - v
    cdf = lambda x: (1 + erf(x / sqrt(2))) / 2
    strike_now = strike * exp(-rate * years)
    if side == "CE":
        result = spot * cdf(d1) - strike_now * cdf(d2)
    else:
        result = strike_now * cdf(-d2) - spot * cdf(-d1)
    return max(0.0, result)


def implied_volatility(spot, strike, years, rate, premium, side):
    low, high = 0.0001, 5.0
    if not option_value(spot, strike, years, rate, low, side) < premium < option_value(spot, strike, years, rate, high, side):
        return None
    for _ in range(48):
        mid = (low + high) / 2
        if option_value(spot, strike, years, rate, mid, side) < premium:
            low = mid
        else:
            high = mid
    return (low + high) / 2
