from src.features.market.upstox import UpstoxClient


class MarketService:
    def __init__(self):
        self.upstox = UpstoxClient()

    async def get_ltp(self, instrument_key: str):
        return await self.upstox.get(
            "/v3/market-quote/ltp",
            params={
                "instrument_key": instrument_key,
            },
        )