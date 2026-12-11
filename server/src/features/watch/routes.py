import asyncio
import json
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from src.features.market.routes import market_service
from src.features.market.upstox import MarketDataError
from src.features.watch.service import Monitor, SEED

router = APIRouter(prefix='/api/watch', tags=['Setup alerts'])
monitor = Monitor()


class WatchConfig(BaseModel):
    enabled: bool
    keys: Annotated[list[Annotated[str, Field(pattern=r'^NSE_EQ\|[A-Z0-9]{12}$')]], Field(max_length=5)]


@router.get('')
async def watch():
    return {**monitor.store.config(),'health':monitor.health,'events':monitor.store.events()}


@router.put('')
async def save(payload: WatchConfig):
    if len(set(payload.keys)) != len(payload.keys):
        raise HTTPException(422,'Watchlist symbols must be unique.')
    names = dict(SEED)
    if any(k not in names for k in payload.keys):
        try:
            await market_service._load_catalogue()
            names.update({row['instrument_key']:row['symbol'] for row in market_service.catalogue})
        except MarketDataError as exc:
            raise HTTPException(503,exc.message) from None
    if any(k not in names for k in payload.keys):
        raise HTTPException(422,'Choose a listed NSE equity.')
    cfg={'enabled':payload.enabled,'instruments':[{'instrument_key':k,'symbol':names[k]} for k in payload.keys]}
    monitor.store.save(cfg)
    monitor.changed.set()
    return cfg


@router.get('/stream')
async def stream(request: Request, after: Annotated[int, Query(ge=0)] = 0):
    try:
        cursor = max(after,int(request.headers.get('last-event-id') or '0'))
    except ValueError:
        cursor = after

    async def events():
        last=cursor
        while not await request.is_disconnected():
            for row in monitor.store.events(last):
                last=row['id']
                yield f'id: {last}\ndata: {json.dumps(row,separators=(",",":"))}\n\n'
            yield ': keep-alive\n\n'
            await asyncio.sleep(4)
    return StreamingResponse(events(),media_type='text/event-stream',
                             headers={'Cache-Control':'no-cache, no-transform','X-Accel-Buffering':'no'})
