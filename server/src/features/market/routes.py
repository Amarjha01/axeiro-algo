from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query

from src.features.market.instruments import UNDERLYING_PATTERN
from src.features.market.service import MarketService
from src.features.market.upstox import MarketDataError

router = APIRouter(prefix="/api/market", tags=["Market"])
market_service = MarketService()
UnderlyingKey = Annotated[str, Query(pattern=UNDERLYING_PATTERN)]


@router.get("/ltp")
async def get_ltp(instrument_key: str):
    try:
        return await market_service.get_ltp(instrument_key)
    except MarketDataError as exc:
        raise HTTPException(503 if exc.status == "needs_token" else 502, detail=exc.message) from exc


@router.get("/stocks")
async def get_stocks(q: Annotated[str, Query(max_length=100)] = ""):
    try:
        return await market_service.stocks(q)
    except MarketDataError as exc:
        return {"status": exc.status, "message": exc.message, "stocks": []}


@router.get("/technical")
async def get_technical(instrument_key: UnderlyingKey, interval: Literal['5m', '15m', '1d'] = '1d'):
    try:
        return await market_service.technical(instrument_key, interval)
    except MarketDataError as exc:
        return {"status": exc.status, "message": exc.message, "indicators": {}, "candles": [], "interval": interval,
                "forming_candle": None, "patterns": [], "forming_patterns": [], "levels": {"support": [], "resistance": []}}


@router.get("/options")
async def get_options(
    instrument_key: UnderlyingKey,
    expiry: date | None = None,
    indicative_spot: Annotated[float | None, Query(gt=0, le=10_000_000)] = None,
):
    try:
        return await market_service.options(instrument_key, expiry, indicative_spot)
    except MarketDataError as exc:
        return {"status": exc.status, "message": exc.message, "expiries": [], "contracts": []}


@router.get("/option-quotes")
async def get_option_quotes(instrument_keys: Annotated[str, Query(min_length=1, max_length=600)]):
    result = await market_service.option_quotes([key.strip() for key in instrument_keys.split(",")])
    if result["status"] == "invalid_request":
        raise HTTPException(422, detail=result["message"])
    return result
