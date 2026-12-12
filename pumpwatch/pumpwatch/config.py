from __future__ import annotations

import os
from dataclasses import dataclass


class ConfigError(Exception):
    pass


def _req(name: str) -> str:
    v = os.environ.get(name, "").strip()
    if not v:
        raise ConfigError(f"{name} is unset")
    return v


def _opt_int(name: str) -> int | None:
    v = os.environ.get(name, "").strip()
    return int(v) if v else None


def _num(name: str, default: str) -> float:
    return float(os.environ.get(name, default) or default)


@dataclass(frozen=True)
class Config:
    rpc_http: str
    rpc_ws: str
    program_id: str
    bot_token: str
    chat_id: str
    create_mint_index: int | None
    initial_delay_s: float
    recheck_delay_s: float
    max_top10_pct: float
    max_dev_pct: float
    max_same_slot_txs: int
    require_mint_revoked: bool
    require_freeze_revoked: bool
    rpc_concurrency: int
    channel_username: str
    db_path: str
    poll_s: float
    track_hours: float
    no_price_timeout_min: float


def load() -> Config:
    return Config(
        rpc_http=_req("SOLANA_RPC_HTTP"),
        rpc_ws=_req("SOLANA_RPC_WS"),
        program_id=_req("PUMPFUN_PROGRAM_ID"),
        bot_token=_req("TELEGRAM_BOT_TOKEN"),
        chat_id=_req("TELEGRAM_CHAT_ID"),
        create_mint_index=_opt_int("CREATE_MINT_ACCOUNT_INDEX"),
        initial_delay_s=_num("INITIAL_DELAY_S", "20"),
        recheck_delay_s=_num("RECHECK_DELAY_S", "300"),
        max_top10_pct=_num("MAX_TOP10_PCT", "35"),
        max_dev_pct=_num("MAX_DEV_PCT", "10"),
        max_same_slot_txs=int(_num("MAX_SAME_SLOT_TXS", "6")),
        require_mint_revoked=os.environ.get("REQUIRE_MINT_AUTH_REVOKED", "1") == "1",
        require_freeze_revoked=os.environ.get("REQUIRE_FREEZE_AUTH_REVOKED", "1") == "1",
        rpc_concurrency=int(_num("RPC_CONCURRENCY", "4")),
        channel_username=_req("TELEGRAM_CHANNEL_USERNAME").lstrip("@"),
        db_path=os.environ.get("DB_PATH", "pumpwatch.db") or "pumpwatch.db",
        poll_s=_num("POLL_S", "30"),
        track_hours=_num("TRACK_HOURS", "24"),
        no_price_timeout_min=_num("NO_PRICE_TIMEOUT_MIN", "15"),
    )
