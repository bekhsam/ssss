from __future__ import annotations

import asyncio

import httpx

BASE = "https://api.helius.xyz/v0"


class HeliusError(Exception):
    pass


class Helius:
    """Enhanced Transactions API. Endpoint paths and parameters recalled from Helius docs, not verified live.
    Errors never include the URL: it carries the API key."""

    def __init__(self, key: str) -> None:
        if not key:
            raise HeliusError("no Helius key (set HELIUS_API_KEY or use a Helius RPC URL with ?api-key=)")
        self._key = key
        self._http = httpx.AsyncClient(timeout=30)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _req(self, method: str, url: str, params: dict | None = None, **kw):
        full = {"api-key": self._key, **(params or {})}
        for attempt in range(3):
            try:
                r = await self._http.request(method, url, params=full, **kw)
            except httpx.HTTPError as e:
                err = type(e).__name__
            else:
                if r.status_code == 200:
                    return r.json()
                err = f"http {r.status_code}"
                if r.status_code not in (429, 500, 502, 503):
                    raise HeliusError(err)
            await asyncio.sleep(1.5 * (2**attempt))
        raise HeliusError(f"request failed: {err}")

    async def address_swaps(self, address: str, before: str | None = None, limit: int = 100) -> list[dict]:
        params: dict = {"limit": limit, "type": "SWAP"}
        if before:
            params["before"] = before
        return await self._req("GET", f"{BASE}/addresses/{address}/transactions", params=params)

    async def parse(self, sigs: list[str]) -> list[dict]:
        out: list[dict] = []
        for i in range(0, len(sigs), 100):
            out += await self._req("POST", f"{BASE}/transactions", json={"transactions": sigs[i:i + 100]})
        return out
