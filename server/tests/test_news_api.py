import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from src.config.settings import settings
from src.features.market.upstox import MarketDataError, UpstoxClient
from src.features.news.routes import get_news_service
from src.features.news.service import NewsService
from src.main import app

INFY = "NSE_EQ|INE009A01021"
RELIANCE = "NSE_EQ|INE002A01018"


def sample(title, *, url="https://www.publisher.example/story", age_hours=1):
    return {
        "heading": title,
        "article_link": url,
        "published_time": int((datetime.now(UTC) - timedelta(hours=age_hours)).timestamp() * 1000),
    }


class NewsEndpointTests(unittest.TestCase):
    def setUp(self):
        self.news = NewsService()
        app.dependency_overrides[get_news_service] = lambda: self.news
        self.addCleanup(app.dependency_overrides.pop, get_news_service)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_only_recent_selected_equity_headlines_return_newest_first_and_cached(self):
        rows = [
            sample("Older Infosys headline", url="https://publisher.example/story?id=older", age_hours=3),
            sample("Infosys earnings headline", age_hours=1),
            sample("Publisher copy", url="https://publisher.example/story?utm_source=test", age_hours=2),
            sample("Old news", url="https://publisher.example/old", age_hours=24 * 9),
            sample("Unsafe URL", url="javascript:alert(1)"),
        ]
        fake = {"status": "success", "data": {
            INFY: rows, RELIANCE: [sample("Wrong finance headline", url="https://publisher.example/wrong")],
        }}
        with patch.object(UpstoxClient, "get", new_callable=AsyncMock, return_value=fake) as fetch:
            params = {"symbol": "infy", "instrument_key": INFY}
            response = self.client.get("/api/news", params=params)
            cached = self.client.get("/api/news", params=params)
            unrelated = self.client.get("/api/news", params={"instrument_key": RELIANCE})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data, cached.json())
        self.assertEqual(data["symbol"], "INFY")
        self.assertEqual(data["instrument_key"], INFY)
        self.assertEqual(data["source"], "Upstox")
        self.assertEqual(data["status"], "ok")
        self.assertEqual([a["title"] for a in data["articles"]], [
            "Infosys earnings headline", "Older Infosys headline",
        ])
        self.assertEqual(data["articles"][0]["source"], "publisher.example")
        self.assertIsNotNone(datetime.fromisoformat(data["articles"][0]["published_at"]).tzinfo)
        self.assertEqual(fetch.await_count, 2)
        self.assertEqual(fetch.await_args_list[0].args, (
            "/v2/news", {"category": "instrument_keys", "instrument_keys": INFY,
                         "page_number": 1, "page_size": 10},
        ))
        self.assertEqual(unrelated.json()["articles"][0]["title"], "Wrong finance headline")

    def test_empty_unconfigured_unavailable_and_invalid_are_distinct(self):
        with patch.object(UpstoxClient, "get", new_callable=AsyncMock, return_value={"data": {}}):
            self.assertEqual(self.client.get("/api/news", params={"instrument_key": INFY}).json()["status"], "empty")
        with patch.object(settings, "upstox_access_token", ""):
            response = self.client.get("/api/news", params={"instrument_key": RELIANCE})
            self.assertEqual(response.json()["status"], "unconfigured")
        with patch.object(settings, "upstox_access_token", "do-not-expose"):
            with patch.object(UpstoxClient, "get", new_callable=AsyncMock,
                              side_effect=MarketDataError("needs_token", "Upstox rejected the token.")):
                response = self.client.get("/api/news", params={"instrument_key": RELIANCE})
        self.assertEqual(response.json()["status"], "unavailable")
        self.assertNotIn("do-not-expose", response.text)
        self.assertEqual(self.client.get("/api/news", params={"instrument_key": "NSE_FO|120"}).status_code, 422)

    def test_invalid_payload_is_not_a_valid_empty_news_feed(self):
        with patch.object(UpstoxClient, "get", new_callable=AsyncMock, return_value={"data": {INFY: "oops"}}):
            data = self.client.get("/api/news", params={"instrument_key": INFY}).json()
        self.assertEqual(data["status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
