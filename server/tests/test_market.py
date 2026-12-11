import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.config.settings import settings
from src.features.market import routes
from src.features.market.analytics import implied_volatility, option_value, wilder_rsi
from src.features.market.service import IST, MarketService
from src.main import app

STOCK = "NSE_EQ|INE002A01018"
CALL = "NSE_FO|12345"
PUT = "NSE_FO|12346"
EXPIRY = "2026-12-29"
DAY = "2026-12-10"


def when(clock, day=DAY):
    return datetime.fromisoformat(f"{day}T{clock}:00").replace(tzinfo=IST)


def millis(value):
    return int(value.timestamp() * 1000)


class FakeUpstox:
    def __init__(self, now, *, stale_iep=False, holiday=False, no_options=False):
        self.now = now
        self.stale_iep = stale_iep
        self.holiday = holiday
        self.no_options = no_options

    async def instruments(self):
        return [
            {"segment": "NSE_EQ", "instrument_type": "EQ", "instrument_key": STOCK,
             "trading_symbol": "RELIANCE", "name": "Reliance Industries Limited"},
            {"segment": "BSE_EQ", "instrument_type": "EQ", "instrument_key": "BSE_EQ|INE002A01018",
             "trading_symbol": "RELIANCE", "name": "Reliance Industries Limited"},
            {"segment": "NSE_FO", "instrument_type": "CE", "instrument_key": CALL,
             "trading_symbol": "RELIANCE DEC CE", "name": "Reliance Industries Limited"},
        ]

    async def get(self, path, params=None):
        if path == "/v2/option/contract":
            return {"data": [] if self.no_options else [{"expiry": EXPIRY}, {"expiry": "2027-01-26"}]}
        if path.startswith("/v2/market/timings/"):
            return {"data": [] if self.holiday else [{
                "exchange": "NFO", "start_time": millis(when("09:15")), "end_time": millis(when("15:45"))
            }]}
        if path == "/v2/option/chain":
            return {"data": [{
                "expiry": params["expiry_date"], "underlying_key": STOCK, "strike_price": 100,
                "call_options": {"instrument_key": CALL}, "put_options": {"instrument_key": PUT},
            }]}
        if path.startswith("/v3/historical-candle/"):
            # Include a same-day candle to ensure incomplete data is never used.
            today = self.now.date()
            rows = []
            for i in reversed(range(70)):
                d = today - timedelta(days=i)
                close = 100 - i / 5
                rows.append([f"{d}T00:00:00+05:30", close, close + 1, close - 1, close, 1000, 0])
            return {"data": {"candles": rows[::-1]}}
        if path == "/v3/market-quote/quotes" and params["instrument_key"] == STOCK:
            return {"data": {"NSE_EQ:RELIANCE": {
                "instrument_token": STOCK, "prev_close_price": 100, "indicative_equilibrium_price": 102,
                "indicative_equilibrium_quantity": 500, "timestamp": (
                    when("09:09", "2026-12-09") if self.stale_iep else when("09:09")).isoformat(),
                "ohlc": {"open": 102, "ts": millis(when("00:00"))},
                "last_trade_time": millis(when("09:16")), "volume": 500,
            }}}
        if path == "/v3/market-quote/quotes":
            return {"data": {
                "nse:call": {"instrument_token": CALL, "prev_close_price": 3, "last_price": 7, "volume": 40,
                             "last_trade_time": millis(when("09:16")), "ohlc": {"ts": millis(when("00:00")), "open": 4}},
                "nse:put": {"instrument_token": PUT, "prev_close_price": 2.5, "last_price": 99, "volume": 40,
                            "last_trade_time": millis(when("15:00", "2026-12-09")),
                            "ohlc": {"ts": millis(when("00:00", "2026-12-09")), "open": 88}},
            }}
        raise AssertionError(f"Unexpected path: {path}")


class TestMarket(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def fixture(self, when_, **kwargs):
        service = MarketService()
        service.upstox = FakeUpstox(when_, **kwargs)
        options = service.options

        async def pinned(key, expiry, indicative_spot=None):
            return await options(key, expiry, indicative_spot, now=when_)

        service.options = pinned
        return patch.object(routes, "market_service", service)

    def test_stock_search_only_nse_equities(self):
        with self.fixture(when("09:10")):
            data = self.client.get("/api/market/stocks", params={"q": "Reliance Industries"}).json()
            self.assertEqual(data["status"], "ok")
            self.assertEqual([row["instrument_key"] for row in data["stocks"]], [STOCK])

    def test_technical_indicators_and_dates(self):
        class FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return when("09:10")

        with self.fixture(when("09:10")), patch("src.features.market.service.datetime", FixedDateTime):
            data = self.client.get("/api/market/technical", params={"instrument_key": STOCK}).json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["as_of"], "2026-12-09")
        self.assertEqual(data["indicators"]["trend"], "bullish")
        self.assertEqual(data["indicators"]["rsi14"], 100)
        self.assertEqual(data["indicators"]["volume_ratio20"], 1)
        self.assertEqual(len(data["candles"]), 65)
        self.assertEqual(data["candles"][-1]["date"], "2026-12-09")

    def test_estimate_with_manual_scenario_anchor(self):
        with self.fixture(when("09:10")):
            data = self.client.get("/api/market/options", params={"instrument_key": STOCK, "indicative_spot": 102}).json()
        self.assertEqual(data["status"], "estimated")
        self.assertEqual(data["expiry"], EXPIRY)
        self.assertEqual(data["underlying_reference"]["kind"], "user_scenario")
        self.assertEqual(data["underlying_reference"]["price"], 102)
        for row in data["contracts"]:
            self.assertEqual(row["trade_status"], "estimated")
            self.assertLess(row["estimated_low"], row["estimated_open"])
            self.assertLess(row["estimated_open"], row["estimated_high"])
            self.assertIsNone(row["actual_open"])

    def test_estimate_never_uses_the_rest_auction_field(self):
        with self.fixture(when("09:10")):
            data = self.client.get("/api/market/options", params={"instrument_key": STOCK}).json()
        self.assertEqual(data["underlying_reference"]["kind"], "previous_close")
        self.assertEqual(data["underlying_reference"]["price"], 100)

    def test_actual_requires_current_session_trade_and_uses_ohlc_not_ltp(self):
        with self.fixture(when("09:20")):
            data = self.client.get("/api/market/options", params={"instrument_key": STOCK}).json()
        self.assertEqual(data["status"], "actual")
        c, p = data["contracts"]
        self.assertEqual((c["actual_open"], c["trade_status"]), (4, "traded"))
        self.assertEqual(c["change_from_previous_close_pct"], 33.33)
        self.assertEqual((p["actual_open"], p["trade_status"]), (None, "awaiting_first_trade"))
        self.assertIsNone(c["estimated_open"])

    def test_holiday_and_no_options(self):
        for kwargs, expected in [({"holiday": True}, "market_closed"), ({"no_options": True}, "no_options")]:
            with self.fixture(when("09:20"), **kwargs):
                data = self.client.get("/api/market/options", params={"instrument_key": STOCK}).json()
            self.assertEqual(data["status"], expected)
            self.assertEqual(data["contracts"], [])

    def test_invalid_expiry_token_or_instrument(self):
        with self.fixture(when("09:20")):
            data = self.client.get("/api/market/options", params={"instrument_key": STOCK, "expiry": "2026-12-28"}).json()
        self.assertEqual(data["status"], "invalid_expiry")
        with patch.object(settings, "upstox_access_token", ""):
            data = self.client.get("/api/market/technical", params={"instrument_key": STOCK}).json()
        self.assertEqual(data["status"], "needs_token")
        self.assertEqual(self.client.get("/api/market/options", params={"instrument_key": CALL}).status_code, 422)
        self.assertEqual(self.client.get("/api/market/options", params={"instrument_key": STOCK, "indicative_spot": 0}).status_code, 422)

    def test_pricing_and_rsi_edge_cases(self):
        self.assertEqual(wilder_rsi([100] * 20), 50)
        self.assertIsNone(wilder_rsi([100] * 14))
        for side in ("CE", "PE"):
            premium = option_value(100, 102, 0.25, 0.06, 0.3, side)
            iv = implied_volatility(100, 102, 0.25, 0.06, premium, side)
            self.assertAlmostEqual(iv, 0.3)
        self.assertIsNone(implied_volatility(100, 100, 0.01, 0.06, 150, "CE"))
