from __future__ import annotations

import os
from dataclasses import dataclass


class ConfigError(Exception):
    pass


def load_dotenv(path: str = ".env") -> None:
    """Minimal .env reader. Real environment variables win over the file. Empty values stay unset."""
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except FileNotFoundError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if v and k not in os.environ:
            os.environ[k] = v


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
class WalletCfg:
    helius_key: str            # "" = wallet features unavailable
    enabled: bool
    chat_id: str
    poll_s: float
    watch_max: int
    min_alert_sol: float
    cooldown_s: float
    whale_min_sol: float
    min_tokens: int
    min_days: float
    min_win: float
    min_pnl_sol: float
    min_roi: float
    max_best_share: float
    min_hold_s: float
    max_tpd: float
    min_coverage: float
    max_idle_days: float
    history_pages: int
    revet_h: float
    discover_min_mult: float
    discover_min_hits: int
    discover_early_swaps: int
    discover_max_sig_calls: int


@dataclass(frozen=True)
class CreatorCfg:
    enabled: bool
    bad_min_rugs: int
    good_min_tokens: int
    good_min_win_ratio: float
    good_alarm: bool
    auto_blacklist_onchain: bool
    rebuild_min: float


def load_creator_cfg() -> CreatorCfg:
    return CreatorCfg(
        enabled=os.environ.get("CREATOR_REPUTATION", "1") == "1",
        bad_min_rugs=int(_num("BAD_MIN_RUGS", "1")), good_min_tokens=int(_num("GOOD_MIN_TOKENS", "2")),
        good_min_win_ratio=_num("GOOD_MIN_WIN_RATIO", "0.6"),
        good_alarm=os.environ.get("GOOD_CREATOR_ALARM", "1") == "1",
        auto_blacklist_onchain=os.environ.get("AUTO_BLACKLIST_ONCHAIN", "1") == "1",
        rebuild_min=_num("CREATOR_REBUILD_MIN", "60"))


def helius_key(rpc_http: str) -> str:
    """Explicit HELIUS_API_KEY, else the api-key query parameter of the RPC URL, else "" (unset)."""
    from urllib.parse import parse_qs, urlparse
    explicit = os.environ.get("HELIUS_API_KEY", "").strip()
    if explicit:
        return explicit
    vals = parse_qs(urlparse(rpc_http).query).get("api-key")
    return vals[0] if vals else ""


def load_wallet_cfg(rpc_http: str, default_chat: str) -> WalletCfg:
    n = _num
    return WalletCfg(
        helius_key=helius_key(rpc_http),
        enabled=os.environ.get("WALLET_WATCH", "1") == "1",
        chat_id=os.environ.get("WALLET_CHAT_ID", "").strip() or default_chat,
        poll_s=n("WALLET_POLL_S", "20"), watch_max=int(n("WALLET_WATCH_MAX", "40")),
        min_alert_sol=n("WALLET_MIN_ALERT_SOL", "5"), cooldown_s=n("WALLET_COOLDOWN_S", "600"),
        whale_min_sol=n("WHALE_MIN_SOL", "1000"),
        min_tokens=int(n("W_MIN_TOKENS", "20")), min_days=n("W_MIN_DAYS", "30"), min_win=n("W_MIN_WIN", "0.45"),
        min_pnl_sol=n("W_MIN_PNL_SOL", "20"), min_roi=n("W_MIN_ROI", "0.15"),
        max_best_share=n("W_MAX_BEST_SHARE", "0.5"), min_hold_s=n("W_MIN_HOLD_S", "120"),
        max_tpd=n("W_MAX_TRADES_PER_DAY", "150"), min_coverage=n("W_MIN_COVERAGE", "0.6"),
        max_idle_days=n("W_MAX_IDLE_DAYS", "7"), history_pages=int(n("W_HISTORY_PAGES", "10")),
        revet_h=n("W_REVET_H", "72"),
        discover_min_mult=n("DISCOVER_MIN_MULT", "5"), discover_min_hits=int(n("DISCOVER_MIN_HITS", "2")),
        discover_early_swaps=int(n("DISCOVER_EARLY_SWAPS", "60")),
        discover_max_sig_calls=int(n("DISCOVER_MAX_SIG_CALLS", "20")),
    )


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
    committee_enabled: bool
    anthropic_api_key: str
    analyst_model: str
    chief_model: str
    committee_rounds: int
    min_confidence: float
    committee_max_per_hour: int
    daily_token_budget: int
    watch_recheck_s: float
    wallet: WalletCfg
    creator: CreatorCfg
    shadow_enabled: bool
    shadow_filter_sample: float
    shadow_max_open: int
    shadow_poll_s: float
    dev_history_enabled: bool
    dev_history_required: bool
    dev_max_tx: int
    dev_max_prior_mints: int
    dev_dead_liq_usd: float
    max_prior_launches: int
    max_dead_ratio: float
    min_dead_sample: int
    min_wallet_age_h: float


def load() -> Config:
    load_dotenv()
    committee_on = os.environ.get("COMMITTEE_ENABLED", "1") == "1"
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
        committee_enabled=committee_on,
        anthropic_api_key=_req("ANTHROPIC_API_KEY") if committee_on else "",
        analyst_model=os.environ.get("ANALYST_MODEL", "claude-haiku-5-5") or "claude-haiku-5-5",
        chief_model=os.environ.get("CHIEF_MODEL", "claude-sonnet-5-5") or "claude-sonnet-5-5",
        committee_rounds=max(1, min(2, int(_num("COMMITTEE_ROUNDS", "2")))),
        min_confidence=_num("MIN_CONFIDENCE", "60"),
        committee_max_per_hour=int(_num("COMMITTEE_MAX_PER_HOUR", "30")),
        daily_token_budget=int(_num("DAILY_TOKEN_BUDGET", "3000000")),
        watch_recheck_s=_num("WATCH_RECHECK_S", "180"),
        creator=load_creator_cfg(),
        wallet=load_wallet_cfg(os.environ.get("SOLANA_RPC_HTTP", ""), os.environ.get("TELEGRAM_CHAT_ID", "")),
        shadow_enabled=os.environ.get("SHADOW_TRACK", "1") == "1",
        shadow_filter_sample=max(0.0, min(1.0, _num("SHADOW_FILTER_SAMPLE", "0.1"))),
        shadow_max_open=int(_num("SHADOW_MAX_OPEN", "100")),
        shadow_poll_s=_num("SHADOW_POLL_S", "60"),
        dev_history_enabled=os.environ.get("DEV_HISTORY_ENABLED", "1") == "1",
        dev_history_required=os.environ.get("DEV_HISTORY_REQUIRED", "0") == "1",
        dev_max_tx=int(_num("DEV_MAX_TX", "30")),
        dev_max_prior_mints=int(_num("DEV_MAX_PRIOR_MINTS", "8")),
        dev_dead_liq_usd=_num("DEV_DEAD_LIQ_USD", "2000"),
        max_prior_launches=int(_num("MAX_PRIOR_LAUNCHES", "5")),
        max_dead_ratio=_num("MAX_DEAD_RATIO", "0.8"),
        min_dead_sample=int(_num("MIN_DEAD_SAMPLE", "3")),
        min_wallet_age_h=_num("MIN_WALLET_AGE_H", "0"),
    )
