import gzip
import json

import httpx

from src.config.settings import settings


class MarketDataError(Exception):
    def __init__(self, status: str, message: str):
        self.status = status
        self.message = message
        super().__init__(message)


class UpstoxClient:
    BASE_URL = "https://api.upstox.com"
    INSTRUMENT_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"

    async def get(self, path: str, params: dict | None = None):
        token = settings.upstox_access_token.strip()
        if not token:
            raise MarketDataError("needs_token", "Set UPSTOX_ACCESS_TOKEN on the server to load market data.")
        try:
            async with httpx.AsyncClient(
                base_url=self.BASE_URL,
                headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
                timeout=10.0,
            ) as client:
                response = await client.get(path, params=params)
                response.raise_for_status()
                data = response.json()
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            if code in (401, 403):
                raise MarketDataError("needs_token", "Upstox rejected the token or its market-data permissions.") from exc
            if code == 429:
                raise MarketDataError("unavailable", "Upstox has rate-limited requests. Try again shortly.") from exc
            raise MarketDataError("unavailable", "Upstox could not supply this market data.") from exc
        except (httpx.RequestError, ValueError, ImportError) as exc:
            raise MarketDataError("unavailable", "Upstox market data is temporarily unavailable.") from exc
        if not isinstance(data, dict) or data.get("status") != "success":
            raise MarketDataError("unavailable", "Upstox did not return a successful market-data response.")
        return data

    async def instruments(self):
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(self.INSTRUMENT_URL)
                response.raise_for_status()
            raw = response.content
            rows = json.loads(gzip.decompress(raw) if raw.startswith(b"\x1f\x8b") else raw)
            if not isinstance(rows, list):
                raise ValueError("Expected instruments list")
            return rows
        except (httpx.HTTPError, OSError, EOFError, ValueError, ImportError) as exc:
            raise MarketDataError("unavailable", "The Upstox NSE instrument catalogue is temporarily unavailable.") from exc
