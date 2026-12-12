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


def _best_pair(data: Any) -> dict | None:
    best, best_liq = None, -1.0
    for p in (data or {}).get("pairs") or []:
        if p.get("chainId") != "solana":
            continue
        try:
            price = float(p["priceUsd"])
        except (KeyError, TypeError, ValueError):
            continue
        if not math.isfinite(price) or price <= 0:
            continue
        liq = float(((p.get("liquidity") or {}).get("usd")) or 0)
        if liq > best_liq:
            best, best_liq = p, liq
    return best


def parse_market_snapshot(data: Any, now_ms: float | None = None) -> dict | None:
    """Field names recalled from DexScreener, not verified on a live response. Missing fields stay None."""
    p = _best_pair(data)
    if p is None:
        return None
    g = lambda d, *ks: _dig(d, ks)  # noqa: E731
    info = p.get("info") or {}
    created = p.get("pairCreatedAt")
    return {
        "name": g(p, "baseToken", "name"), "symbol": g(p, "baseToken", "symbol"),
        "price_usd": float(p["priceUsd"]), "liquidity_usd": g(p, "liquidity", "usd"),
        "fdv": p.get("fdv"), "market_cap": p.get("marketCap"),
        "volume_m5": g(p, "volume", "m5"), "volume_h1": g(p, "volume", "h1"),
        "buys_m5": g(p, "txns", "m5", "buys"), "sells_m5": g(p, "txns", "m5", "sells"),
        "buys_h1": g(p, "txns", "h1", "buys"), "sells_h1": g(p, "txns", "h1", "sells"),
        "price_change_m5": g(p, "priceChange", "m5"), "price_change_h1": g(p, "priceChange", "h1"),
        "pair_age_s": (now_ms - created) / 1000 if (now_ms and created) else None,
        "websites": [w.get("url") for w in info.get("websites") or [] if isinstance(w, dict)][:3],
        "socials": [s.get("url") for s in info.get("socials") or [] if isinstance(s, dict)][:4],
    }


def _dig(d: Any, keys: tuple) -> Any:
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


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

    async def _get(self, mint: str):
        try:
            r = await self._http.get(URL.format(mint=mint))
            return r.json() if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            return None

    async def quote(self, mint: str) -> Quote | None:
        return parse_best_quote(await self._get(mint))

    async def snapshot(self, mint: str) -> dict | None:
        import time
        return parse_market_snapshot(await self._get(mint), time.time() * 1000)
