from __future__ import annotations

from dataclasses import dataclass, field

from .config import Config
from .rpc import Rpc


@dataclass
class Metrics:
    mint_authority_revoked: bool
    freeze_authority_revoked: bool
    top10_pct: float          # excludes the largest account (assumed bonding curve, heuristic)
    dev_pct: float
    same_slot_txs: int
    dev_history: str = "unchecked (needs an indexer, not implemented)"


@dataclass
class Verdict:
    passed: bool
    reasons: list[str] = field(default_factory=list)


def top_share_pct(amounts: list[int], supply: int, n: int = 10, skip_largest: bool = True) -> float:
    if supply <= 0:
        raise ValueError("supply must be positive")
    xs = sorted((a for a in amounts if a >= 0), reverse=True)
    if skip_largest and xs:
        xs = xs[1:]
    return 100.0 * sum(xs[:n]) / supply


def evaluate(m: Metrics, cfg: Config) -> Verdict:
    why: list[str] = []
    if cfg.require_mint_revoked and not m.mint_authority_revoked:
        why.append("mint authority not revoked")
    if cfg.require_freeze_revoked and not m.freeze_authority_revoked:
        why.append("freeze authority not revoked")
    if m.top10_pct > cfg.max_top10_pct:
        why.append(f"top10 {m.top10_pct:.1f}% > {cfg.max_top10_pct:g}%")
    if m.dev_pct > cfg.max_dev_pct:
        why.append(f"dev holds {m.dev_pct:.1f}% > {cfg.max_dev_pct:g}%")
    if m.same_slot_txs > cfg.max_same_slot_txs:
        why.append(f"{m.same_slot_txs} txs in creation slot > {cfg.max_same_slot_txs}")
    return Verdict(not why, why)


async def gather(rpc: Rpc, mint: str, creator: str, create_slot: int, create_sig: str) -> Metrics:
    info = await rpc.call("getAccountInfo", [mint, {"encoding": "jsonParsed", "commitment": "confirmed"}])
    val = (info or {}).get("value")
    parsed = (((val or {}).get("data") or {}).get("parsed") or {}).get("info")
    if not isinstance(parsed, dict):
        raise ValueError("mint account not parseable as SPL mint")

    sup = await rpc.call("getTokenSupply", [mint, {"commitment": "confirmed"}])
    supply = int(sup["value"]["amount"])

    big = await rpc.call("getTokenLargestAccounts", [mint, {"commitment": "confirmed"}])
    amounts = [int(x["amount"]) for x in big["value"]]

    dev = await rpc.call(
        "getTokenAccountsByOwner",
        [creator, {"mint": mint}, {"encoding": "jsonParsed", "commitment": "confirmed"}],
    )
    dev_amt = sum(
        int(a["account"]["data"]["parsed"]["info"]["tokenAmount"]["amount"]) for a in dev["value"]
    )

    sigs = await rpc.call("getSignaturesForAddress", [mint, {"limit": 100, "commitment": "confirmed"}])
    same_slot = sum(1 for s in sigs if s.get("slot") == create_slot and s["signature"] != create_sig)

    return Metrics(
        mint_authority_revoked=parsed.get("mintAuthority") is None,
        freeze_authority_revoked=parsed.get("freezeAuthority") is None,
        top10_pct=top_share_pct(amounts, supply),
        dev_pct=100.0 * dev_amt / supply,
        same_slot_txs=same_slot,
    )
