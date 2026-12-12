import re
from pumpwatch.checks import Metrics
from pumpwatch.committee import Decision
from pumpwatch.fmt import duration, n, pct, price, usd
from pumpwatch.telegram import alert_text, final_caption, milestone_caption, wallet_alert_text
from pumpwatch.trades import Trade


def test_fmt():
    assert n(1234.5, 1) == "1 234,5" and n(None) == "n/d"
    assert usd(48000) == "$48,0K" and usd(2_500_000) == "$2,5M" and usd(None) == "n/d"
    assert pct(18.44, 1) == "18,4 %" and pct(8, 0, True) == "+8 %"
    assert price(0.0000636) == "$0,0000636" and price(1.5) == "$1,5000"
    assert duration(45) == "45 s" and duration(900) == "15 min" and duration(7800) == "2 h 10" and duration(5 * 86400) == "5 j"


M = Metrics(True, False, 18.44, 3.2, 2, "x", {"prior_launches": 1, "scanned_txs": 14, "sampled_mints": 1,
            "dead_or_unlisted": 0, "own_prior": 0, "own_bad": 0, "oldest_seen_age_h": 312.0, "truncated": True})
SNAP = {"name": "Exemple", "symbol": "EXM", "market_cap": 48000, "liquidity_usd": 9500, "volume_m5": 3200,
        "volume_h1": 21000, "buys_m5": 31, "sells_m5": 12, "price_change_m5": 8.0, "price_change_h1": 35.0,
        "pair_age_s": 240, "websites": ["https://exemple.test"], "socials": ["https://x.com/exemple"]}
D = Decision("GO", 72, ["raison"], ["risque"], "résumé")
plain = lambda s: re.sub(r"<[^>]+>", "", s)


def test_alert_full_and_degraded():
    t = plain(alert_text("MINT", "DEVWALLETADDRESS", M, D, SNAP))
    for needle in ("Capitalisation : $48,0K", "5 min $3,2K", "31 achats / 12 ventes", "NON retiré ❌", "retiré ✅",
                   "Top 10 des holders (hors plus gros compte) : 18,4 %", "Comité IA : GO", "ou plus", "site"):
        assert needle in t, needle
    assert "Non vérifié" not in t
    t2 = plain(alert_text("MINT", "DEVWALLETADDRESS", Metrics(True, True, 5, 1, 0, "échec"), None, None))
    assert "indisponibles" in t2 and "Non vérifié : données de marché, historique du développeur" in t2


def test_wallet_alert_and_captions():
    tr = Trade(0, "s", "MINT", "buy", 12.5, 1000.0)
    st = {"realized_sol": 84.2, "roi": 0.36, "win_rate": 0.58, "closed_tokens": 41, "span_days": 96.0,
          "trades_per_day": 0.4, "median_hold_s": 7800, "best_token_share": 0.22, "coverage": 0.91, "truncated": True}
    t = plain(wallet_alert_text("whale", tr, "WALLETADDRESSXYZ", st, 3200.0, SNAP, None))
    for needle in ("Baleine vérifiée", "ACHAT", "12,50 SOL", "84,2 SOL", "+36 %", "58 % sur 41", "2 h 10", "22 %", "tronqué"):
        assert needle in t, needle
    assert "x5" in plain(milestone_caption("EXM", "M", "x5", 5.3, 1.2e-5, 6.36e-5, 14, 9.0))
    assert "Plus haut atteint : 9,00x" in plain(milestone_caption("EXM", "M", "x5", 5.3, 1.2e-5, 6.36e-5, 14, 9.0))
    assert "-50 %" in plain(milestone_caption("EXM", "M", "-50%", 0.5, 1.0, 0.5, 3))
    assert "Bilan final" in final_caption("EXM", "M", 5.0, 1.2, 24)
