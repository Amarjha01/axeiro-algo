import httpx
from src.config.settings import settings


class UpstoxClient:
    BASE_URL = "https://api.upstox.com"

    def __init__(self):
        self.headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {settings.upstox_access_token}",
        }

    async def get(
        self,
        path: str,
        params: dict | None = None,
    ):
        async with httpx.AsyncClient(
            base_url=self.BASE_URL,
            headers=self.headers,
            timeout=15.0,
        ) as client:
            response = await client.get(
                path,
                params=params,
            )

            response.raise_for_status()

            return response.json()