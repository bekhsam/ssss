"""Backtest de la strategie de bascule.

Deux modes STRICTEMENT distincts :
 * REEL   : rejoue les cotations authentiques enregistrees par le moteur (table `quotes`), toutes
            les 5 min, a partir du jour d'installation. Aucun historique anterieur n'est disponible
            gratuitement sans cle (WhatToMine ne publie pas d'export historique de revenus GPU).
 * SYNTHETIQUE : series generees aleatoirement pour tester le comportement de l'algorithme
            (frequence de bascule, pertes). NE MESURE PAS une rentabilite reelle.

Metriques : revenu estime cumule, revenu de l'oracle (toujours la meilleure, sans cout), revenu
statique (meilleure crypto fixe), nombre de bascules, temps perdu en bascule, drawdown du revenu
journalier glissant.
"""
from __future__ import annotations

import math
import random
from collections import defaultdict

from .profit import Switcher


def run(series: list[tuple[float, dict[str, float]]], *, margin=0.10, confirm_s=900, min_run_s=1800,
        max_switches_per_day=8, switch_cost_s=120.0) -> dict:
    """series : [(ts, {profil: usd_jour})] trie par date."""
    if len(series) < 2:
        raise ValueError("Pas assez de points pour un backtest")
    sw = Switcher(margin, confirm_s, min_run_s, max_switches_per_day)
    revenue = oracle = 0.0
    switches = 0
    lost_s = 0.0
    daily = defaultdict(float)
    statics = defaultdict(float)
    current = None
    for (ts, scores), (ts2, _) in zip(series, series[1:]):
        dt = ts2 - ts
        if dt <= 0 or dt > 3600:
            continue   # trou de donnees : non compte (ni gain ni perte)
        target, _ = sw.decide(scores, ts)
        switched = target != current and current is not None and target is not None
        if switched:
            switches += 1
            lost_s += min(switch_cost_s, dt)
        current = target
        prod = max(0.0, dt - (switch_cost_s if switched else 0.0))
        if target:
            gain = scores[target] * prod / 86400
            revenue += gain
            daily[int(ts // 86400)] += gain
        if scores:
            oracle += max(scores.values()) * dt / 86400
        for k, v in scores.items():
            statics[k] += v * dt / 86400
    days = sorted(daily)
    vals = [daily[d] for d in days]
    peak, dd = -math.inf, 0.0
    for v in vals:
        peak = max(peak, v)
        if peak > 0:
            dd = max(dd, (peak - v) / peak)
    best_static = max(statics.items(), key=lambda x: x[1]) if statics else (None, 0.0)
    span = series[-1][0] - series[0][0]
    return {"points": len(series), "span_days": span / 86400, "revenue_usd": revenue, "oracle_usd": oracle,
            "best_static": best_static[0], "best_static_usd": best_static[1], "switches": switches,
            "switches_per_day": switches / max(span / 86400, 1e-9), "lost_production_s": lost_s,
            "capture_ratio": revenue / oracle if oracle else 0.0, "max_daily_drawdown": dd}


def from_store(store, since: float = 0.0) -> list[tuple[float, dict[str, float]]]:
    rows = store.query("select ts, profile, usd_day from quotes where ts>=? order by ts", (since,))
    grouped: dict[float, dict[str, float]] = {}
    for ts, profile, usd in rows:
        key = round(ts)   # une mise a jour de cotations = un horodatage
        grouped.setdefault(key, {})[profile] = usd
    return sorted(grouped.items())


def synthetic(days=30, step_s=300, coins=("A", "B", "C"), seed=1, vol=0.02) -> list[tuple[float, dict[str, float]]]:
    """Marche aleatoire log-normale : SIMULATION, pas des donnees de marche."""
    rnd = random.Random(seed)
    level = {c: 1.0 + 0.1 * i for i, c in enumerate(coins)}
    out = []
    for i in range(int(days * 86400 / step_s)):
        for c in coins:
            level[c] *= math.exp(rnd.gauss(0, vol))
        out.append((i * step_s, dict(level)))
    return out
