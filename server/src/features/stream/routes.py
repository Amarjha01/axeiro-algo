import re
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from src.features.market.instruments import INDEX_KEYS
from src.features.stream.service import VIX, events

router = APIRouter(prefix='/api/stream', tags=['Live market data'])
KEY = re.compile(r'(?:NSE_FO\|[0-9]{1,12}|NSE_EQ\|[A-Z0-9]{12})')


@router.get('/options')
async def stream_options(instrument_keys: Annotated[str, Query(min_length=1, max_length=600)]):
    keys = [key.strip() for key in instrument_keys.split(',')]
    if not 1 <= len(keys) <= 25 or any(key not in INDEX_KEYS and key != VIX and not KEY.fullmatch(key) for key in keys):
        raise HTTPException(422, detail='Choose 1–25 NSE stock, index, option or India VIX instrument keys.')
    return StreamingResponse(events(list(dict.fromkeys(keys))), media_type='text/event-stream',
                             headers={'Cache-Control': 'no-cache, no-transform', 'X-Accel-Buffering': 'no'})
