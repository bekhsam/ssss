from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass

import websockets

from .config import Config
from .rpc import Rpc

log = logging.getLogger("scanner")
WSOL = "So11111111111111111111111111111111111111112"


@dataclass(frozen=True)
class Launch:
    mint: str
    creator: str
    slot: int
    signature: str


async def resolve_launch(rpc: Rpc, cfg: Config, sig: str) -> Launch | None:
    tx = await rpc.call(
        "getTransaction",
        [sig, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0, "commitment": "confirmed"}],
    )
    if not tx:
        return None
    keys = tx["transaction"]["message"]["accountKeys"]
    creator = keys[0]["pubkey"]
    mints = {b["mint"] for b in (tx["meta"].get("postTokenBalances") or [])} - {WSOL}
    if len(mints) == 1:
        return Launch(next(iter(mints)), creator, int(tx["slot"]), sig)
    if not mints and cfg.create_mint_index is not None:
        for ix in tx["transaction"]["message"]["instructions"]:
            if ix.get("programId") == cfg.program_id and "accounts" in ix:
                try:
                    return Launch(ix["accounts"][cfg.create_mint_index], creator, int(tx["slot"]), sig)
                except IndexError:
                    return None
    log.info("mint unresolved for %s (mints=%d)", sig, len(mints))
    return None


async def stream_creates(cfg: Config, out: asyncio.Queue[str]) -> None:
    backoff = 1.0
    while True:
        try:
            async with websockets.connect(cfg.rpc_ws, ping_interval=20) as ws:
                await ws.send(json.dumps({
                    "jsonrpc": "2.0", "id": 1, "method": "logsSubscribe",
                    "params": [{"mentions": [cfg.program_id]}, {"commitment": "confirmed"}],
                }))
                backoff = 1.0
                async for raw in ws:
                    msg = json.loads(raw)
                    v = (msg.get("params") or {}).get("result", {}).get("value")
                    if not v or v.get("err"):
                        continue
                    # Matches "Instruction: Create" and variants. Confirm the exact log text on a real tx.
                    if any(l.startswith("Program log: Instruction: Create") for l in v.get("logs", [])):
                        out.put_nowait(v["signature"])
        except (websockets.WebSocketException, OSError) as e:
            log.warning("ws dropped: %s (retry in %.0fs)", e, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)
