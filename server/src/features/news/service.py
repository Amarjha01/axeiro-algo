"""Recent, attributed press headlines attached to a selected NSE equity."""
import re
from collections import OrderedDict
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import BaseModel

from src.features.market.upstox import MarketDataError, UpstoxClient

LOOKBACK_DAYS = 7
ARTICLE_LIMIT = 10


class Article(BaseModel):
    title: str
    url: str
    source: str
    published_at: datetime


class NewsResult(BaseModel):
    instrument_key: str
    symbol: str | None = None
    source: str = "Upstox"
    status: Literal["ok", "empty", "unconfigured", "unavailable"]
    as_of: datetime
    articles: list[Article]
    message: str | None = None


def clean_articles(rows: list, now: datetime) -> list[Article]:
    candidates = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        title = item.get("heading")
        url = item.get("article_link")
        timestamp = item.get("published_time")
        if not isinstance(title, str) or not title.strip() or not isinstance(url, str):
            continue
        if not isinstance(timestamp, (int, float)) or isinstance(timestamp, bool):
            continue
        if any(char.isspace() or ord(char) < 32 for char in url) or "\\" in url:
            continue
        try:
            parts = urlsplit(url)
            when = datetime.fromtimestamp(timestamp / 1000, tz=UTC)
        except (OverflowError, OSError, ValueError):
            continue
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
            continue
        if not now - timedelta(days=LOOKBACK_DAYS) <= when <= now:
            continue

        # Tracking tags and fragments do not identify a different article.
        query_key = urlencode(sorted((key, value) for key, value in parse_qsl(parts.query)
                                    if not key.casefold().startswith("utm_")))
        url_key = urlunsplit(("", parts.netloc.casefold().removeprefix("www."),
                            parts.path.rstrip("/"), query_key, ""))
        title_key = " ".join(re.findall(r"[^\W_]+", title.casefold()))
        source = parts.hostname.removeprefix("www.")
        article = Article(title=title.strip(), url=url, source=source, published_at=when)
        candidates.append((when, url_key, title_key, article))

    seen_urls, seen_titles, articles = set(), set(), []
    for _, url_key, title_key, article in sorted(candidates, key=lambda row: row[0], reverse=True):
        if url_key in seen_urls or title_key in seen_titles:
            continue
        seen_urls.add(url_key)
        seen_titles.add(title_key)
        articles.append(article)
        if len(articles) == ARTICLE_LIMIT:
            break
    return articles


class NewsService:
    def __init__(self, client: UpstoxClient | None = None):
        self.client = client if client is not None else UpstoxClient()
        self.cache: OrderedDict[str, tuple[float, NewsResult]] = OrderedDict()

    async def list_for_stock(self, instrument_key: str, symbol: str | None) -> NewsResult:
        if (found := self.cache.get(instrument_key)) and monotonic() < found[0]:
            self.cache.move_to_end(instrument_key)
            return found[1].model_copy(update={"symbol": symbol})

        now = datetime.now(UTC)
        try:
            payload = await self.client.get("/v2/news", {
                "category": "instrument_keys", "instrument_keys": instrument_key,
                "page_number": 1, "page_size": ARTICLE_LIMIT,
            })
            data = payload.get("data")
            if not isinstance(data, dict):
                raise MarketDataError("unavailable", "Upstox did not return a valid news response.")
            rows = data.get(instrument_key, [])
            if not isinstance(rows, list):
                raise MarketDataError("unavailable", "Upstox did not return a valid news response.")
            articles = clean_articles(rows, datetime.now(UTC))
        except MarketDataError as exc:
            unconfigured = exc.status == "needs_token" and not self._token_is_configured()
            return NewsResult(
                instrument_key=instrument_key, symbol=symbol,
                status="unconfigured" if unconfigured else "unavailable",
                as_of=now, articles=[], message=exc.message,
            )

        result = NewsResult(
            instrument_key=instrument_key,
            status="ok" if articles else "empty", as_of=now, articles=articles,
            message=None if articles else f"No matching headlines from Upstox in the past {LOOKBACK_DAYS} days.",
        )
        self.cache[instrument_key] = (monotonic() + 180, result)
        self.cache.move_to_end(instrument_key)
        if len(self.cache) > 128:
            self.cache.popitem(last=False)
        return result.model_copy(update={"symbol": symbol})

    @staticmethod
    def _token_is_configured() -> bool:
        from src.config.settings import settings

        return bool(settings.upstox_access_token.strip())
