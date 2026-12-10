from fastapi import APIRouter
from src.features.market.service import MarketService


router = APIRouter(
    prefix="/api/market",
    tags=["Market"],
)

market_service = MarketService()


@router.get("/ltp")
async def get_ltp(instrument_key: str):
    return await market_service.get_ltp(instrument_key)