from fastapi import FastAPI
from src.features.market.routes import router as market_router

app = FastAPI(
    title="Axeiro Algo",
    version="0.1.0",
)

app.include_router(market_router)


@app.get("/")
async def root():
    return {
        "message": "Axeiro Algo server is running"
    }