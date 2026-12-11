import unittest
from datetime import datetime

from src.features.context.service import (
    IST, NIFTY, VIX, ContextService, _benchmarks, _breadth, _nifty_intraday, _quote_card,
)
from src.features.market.upstox import MarketDataError


DAY = "2026-12-11"
AS_OF = datetime(2026, 12, 11, 9, 27, tzinfo=IST)
SAMPLE = [
    {"name": "S&P", "segment": "GLOBAL_INDEX", "instrument_key": "GLOBAL_INDEX|^GSPC", "latency": "900 Seconds"},
    {"name": "DAX", "segment": "GLOBAL_INDEX", "instrument_key": "GLOBAL_INDEX|^GDAXI", "latency": "120 Seconds"},
    {"name": "NIKKEI 225", "segment": "GLOBAL_INDEX", "instrument_key": "GLOBAL_INDEX|^N225", "latency": "20 Seconds"},
]


class ContextTests(unittest.TestCase):
    def test_nifty_excludes_unfinished_and_prior_bars_and_sorts_ascending(self):
        result = {}
        _nifty_intraday(result, [
            [f"{DAY}T09:25:00+05:30", 101, 300, 99, 200],  # unfinished at 09:27
            [f"{DAY}T09:20:00+05:30", 100, 104, 99, 102],
            [f"{DAY}T09:15:00+05:30", 100, 101, 99, 100],
            ["2026-12-10T09:15:00+05:30", 77, 100, 70, 97],
        ], AS_OF)
        self.assertEqual(result["intraday_change_pct"], 2.0)
        self.assertEqual(result["trend"], "up")
        self.assertTrue(result["trend_observed_at"].startswith(f"{DAY}T09:25"))

    def test_fresh_api_envelope_does_not_make_old_quote_fresh(self):
        raw = {
            "last_price": 101,
            "prev_close_price": 100,
            "last_trade_time": str(int(datetime(2026, 12, 10, 15, 30, tzinfo=IST).timestamp() * 1000)),
            "timestamp": AS_OF.isoformat(),
        }
        card = _quote_card(NIFTY, "Nifty 50", raw, AS_OF)
        self.assertEqual(card["status"], "stale")
        self.assertEqual(card["trend"], "unavailable")
        self.assertEqual(card["change_pct"], 1.0)

    def test_missing_markets_not_included_in_breadth(self):
        def card(trend, status="ok"):
            return {"trend": trend, "status": status, "observed_at": AS_OF.isoformat()}
        self.assertEqual(_breadth([card("up"), card("up"), card("down", "stale")])["trend"], "up")
        self.assertEqual(_breadth([card("up"), card("down"), card("flat")])["trend"], "mixed")
        self.assertEqual(_breadth([card("up"), card("down", "stale")])["status"], "unavailable")
        self.assertEqual(_breadth([card("up"), card("up"), card("down", "stale")])["status"], "partial")

    def test_benchmark_keys_are_resolved_and_not_guessed_when_missing(self):
        self.assertEqual(_benchmarks(SAMPLE[:1]), [
            ("S&P 500", "US", "GLOBAL_INDEX|^GSPC", 900),
            ("DAX", "Europe", None, None),
            ("Nikkei 225", "Asia", None, None),
        ])


class _FakeBroker:
    def __init__(self, error=False):
        self.error = error

    async def get(self, path, params=None):
        if self.error:
            raise MarketDataError("needs_token", "Set UPSTOX_ACCESS_TOKEN on the server.")
        if "intraday" in path:
            return {"data": {"candles": [[f"{DAY}T09:15:00+05:30", 100, 103, 99, 101]]}}
        keys = params["instrument_key"].split(",")
        return {"data": {
            key.replace("|", ":", 1): {
                "instrument_token": key, "last_price": 102, "prev_close_price": 100,
                "last_trade_time": str(int(AS_OF.timestamp() * 1000)),
            } for key in keys
        }}


class _MockedService(ContextService):
    async def _global_instruments(self):
        return SAMPLE


class ContextSnapshotTests(unittest.IsolatedAsyncioTestCase):
    async def test_full_snapshot_keeps_trend_and_quote_bases_separate(self):
        output = await _MockedService(_FakeBroker()).snapshot(AS_OF)
        self.assertEqual(output["nifty"]["change_pct"], 2)
        self.assertEqual(output["nifty"]["intraday_change_pct"], 1)
        self.assertEqual(output["india_vix"]["symbol"], VIX)
        self.assertEqual(output["global"]["counts"], {"up": 3, "down": 0, "flat": 0})
        self.assertEqual(output["global"]["components"][0]["data_delay_seconds"], 900)
        self.assertEqual(output["warnings"], [])

    async def test_no_auth_returns_unavailable_not_fake_levels(self):
        output = await _MockedService(_FakeBroker(error=True)).snapshot(AS_OF)
        for key in ["nifty", "india_vix", "global"]:
            self.assertEqual(output[key]["status"], "unavailable")
        self.assertIn("UPSTOX_ACCESS_TOKEN", output["warnings"][0])
