from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import httpx

# Endpoint shape recalled, not verified from a live response. Confirm with one real mint before trusting it.
URL = "https://api.dexscreener.com/latest/dex/tokens/{mint}"


@dataclass(frozen=True)
class Quote:
    price_usd: float
    symbol: str
    liquidity_usd: float


def parse_best_quote(data: Any) -> Quote | None:
    pairs = (data or {}).get("pairs") or []
    best: Quote | None = None
    for p in pairs:
        if p.get("chainId") != "solana":
            continue
        try:
            price = float(p["priceUsd"])
        except (KeyError, TypeError, ValueError):
            continue
        if not math.isfinite(price) or price <= 0:
            continue
        liq = float(((p.get("liquidity") or {}).get("usd")) or 0)
        q = Quote(price, str((p.get("baseToken") or {}).get("symbol") or "?"), liq)
        if best is None or q.liquidity_usd > best.liquidity_usd:
            best = q
    return best


class Prices:
    def __init__(self) -> None:
        self._http = httpx.AsyncClient(timeout=10)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def quote(self, mint: str) -> Quote | None:
        try:
            r = await self._http.get(URL.format(mint=mint))
            if r.status_code != 200:
                return None
            return parse_best_quote(r.json())
        except (httpx.HTTPError, ValueError):
            return None
