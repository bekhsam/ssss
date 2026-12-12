from __future__ import annotations

import asyncio
from typing import Any

import httpx


class RpcError(Exception):
    pass


class Rpc:
    def __init__(self, url: str, concurrency: int) -> None:
        self._url = url
        self._sem = asyncio.Semaphore(concurrency)
        self._http = httpx.AsyncClient(timeout=15)
        self._id = 0

    async def aclose(self) -> None:
        await self._http.aclose()

    async def call(self, method: str, params: list[Any], retries: int = 3) -> Any:
        last: Exception | None = None
        for attempt in range(retries):
            async with self._sem:
                self._id += 1
                body = {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}
                try:
                    r = await self._http.post(self._url, json=body)
                    if r.status_code == 429:
                        raise RpcError("rate limited (429)")
                    r.raise_for_status()
                    j = r.json()
                except (httpx.HTTPError, RpcError, ValueError) as e:
                    last = e
                else:
                    if "error" in j:
                        last = RpcError(str(j["error"]))
                    else:
                        return j.get("result")
            await asyncio.sleep(0.5 * (2**attempt))
        raise RpcError(f"{method} failed: {last}")
