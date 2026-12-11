from fastapi import APIRouter, Depends

from src.features.context.service import ContextService, get_context_service

router = APIRouter(prefix="/api/context", tags=["market context"])


@router.get("")
async def market_context(service: ContextService = Depends(get_context_service)) -> dict:
    return await service.snapshot()
