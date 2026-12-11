from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from src.features.news.service import NewsResult, NewsService

router = APIRouter(prefix="/api/news", tags=["News"])


@lru_cache(maxsize=1)
def get_news_service() -> NewsService:
    return NewsService()


@router.get("", response_model=NewsResult)
async def get_news(
    instrument_key: Annotated[str, Query(pattern=r"^NSE_EQ\|IN[A-Z0-9]{10}$")],
    service: Annotated[NewsService, Depends(get_news_service)],
    symbol: Annotated[str | None, Query(max_length=24, pattern=r"^[A-Za-z0-9][A-Za-z0-9&.-]*$")] = None,
):
    return await service.list_for_stock(instrument_key, symbol.upper() if symbol else None)
