from fastapi import FastAPI
from src.features.market.routes import router as market_router
from src.features.news.routes import router as news_router
from src.features.paper.routes import router as paper_router
from src.features.stream.routes import router as stream_router
from src.features.context.routes import router as context_router
from src.features.backtest.routes import router as backtest_router

app = FastAPI(
    title="Axeiro Algo",
    version="0.1.0",
)

app.include_router(market_router)
app.include_router(news_router)
app.include_router(paper_router)
app.include_router(stream_router)
app.include_router(context_router)
app.include_router(backtest_router)


@app.get("/")
async def root():
    return {
        "message": "Axeiro Algo server is running"
    }
