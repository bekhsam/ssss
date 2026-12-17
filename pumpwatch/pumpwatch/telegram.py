from __future__ import annotations

import html
import json
import time

import httpx

from .fmt import duration, n, pct, price, usd

DISCLAIMER = ("⚠️ Pas un conseil financier. Les filtres réduisent des risques connus, ils ne les suppriment pas. "
              "La plupart des nouveaux tokens tombent à zéro.")
E = html.escape


def post_link(username: str, msg_id: int) -> str:
    return f"https://t.me/{username}/{msg_id}"


def dex_link(mint: str) -> str:
    return f"https://dexscreener.com/solana/{mint}"


def keyboard(*rows: list[tuple[str, str]]) -> dict:
    return {"inline_keyboard": [[{"text": t, "url": u} for t, u in row] for row in rows]}


class Telegram:
    def __init__(self, token: str, chat_id: str) -> None:
        self._base = f"https://api.telegram.org/bot{token}/"
        self._chat = chat_id
        self._http = httpx.AsyncClient(timeout=30)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _call(self, method: str, data: dict, files: dict | None = None) -> int:
        data = {"chat_id": self._chat, **data}
        if files:
            data = {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in data.items()}
            r = await self._http.post(self._base + method, data=data, files=files)
        else:
            r = await self._http.post(self._base + method, json=data)
        r.raise_for_status()
        return int(r.json()["result"]["message_id"])

    @staticmethod
    def _extra(reply_to: int | None, buttons: dict | None, silent: bool = False) -> dict:
        d: dict = {"disable_notification": True} if silent else {}
        if reply_to:
            d["reply_parameters"] = {"message_id": reply_to}
        if buttons:
            d["reply_markup"] = buttons
        return d

    async def send(self, text: str, reply_to: int | None = None, buttons: dict | None = None,
                   silent: bool = False) -> int:
        return await self._call("sendMessage", {"text": text, "parse_mode": "HTML",
                                                "disable_web_page_preview": True,
                                                **self._extra(reply_to, buttons, silent)})

    async def send_photo(self, png: bytes, caption: str, reply_to: int | None = None,
                         buttons: dict | None = None, silent: bool = False) -> int:
        return await self._call("sendPhoto", {"caption": caption, "parse_mode": "HTML",
                                              **self._extra(reply_to, buttons, silent)},
                                files={"photo": ("chart.png", png, "image/png")})

    async def send_animation(self, gif: bytes, reply_to: int | None = None, silent: bool = False) -> int:
        return await self._call("sendAnimation", self._extra(reply_to, None, silent),
                                files={"animation": ("milestone.gif", gif, "image/gif")})


def _yes(ok: bool) -> str:
    return "retiré ✅" if ok else "NON retiré ❌"


def _short(a: str) -> str:
    return f"{a[:4]}…{a[-4:]}"


def _market_lines(snap: dict | None) -> list[str]:
    if not snap:
        return ["Pas encore indexé sur DexScreener : données de marché indisponibles pour l'instant."]
    out = [f"Capitalisation : {usd(snap.get('market_cap'))} | Liquidité : {usd(snap.get('liquidity_usd'))}",
           f"Volume : 5 min {usd(snap.get('volume_m5'))} | 1 h {usd(snap.get('volume_h1'))}"]
    b5, s5 = snap.get("buys_m5"), snap.get("sells_m5")
    if b5 is not None and s5 is not None:
        out.append(f"Transactions (5 min) : {b5} achats / {s5} ventes")
    c5, c1 = snap.get("price_change_m5"), snap.get("price_change_h1")
    if c5 is not None or c1 is not None:
        out.append(f"Variation du prix : 5 min {pct(c5, 0, True)} | 1 h {pct(c1, 0, True)}")
    if snap.get("pair_age_s") is not None:
        out.append(f"Âge de la paire : {duration(snap['pair_age_s'])}")
    return out


def _dev_lines(creator: str, m) -> list[str]:
    out = [f"<a href=\"https://solscan.io/account/{E(creator)}\">{E(_short(creator))}</a>"]
    d = m.dev_detail
    if not d:
        out.append(E(m.dev_history))
        return out
    age = "n/d" if d.get("oldest_seen_age_h") is None else duration(d["oldest_seen_age_h"] * 3600)
    plus = " ou plus" if d.get("truncated") else ""
    out.append(f"Lancements précédents : {d['prior_launches']} (sur ses {d['scanned_txs']} dernières transactions)")
    out.append(f"Anciens tokens morts ou non listés : {d['dead_or_unlisted']} sur {d['sampled_mints']} relevés")
    out.append(f"Nos suivis passés de ce développeur : {d['own_bad']} mauvais sur {d['own_prior']}")
    out.append(f"Portefeuille vu depuis : {age}{plus}")
    return out


def _rep_line(rep) -> str | None:
    if rep is None or rep.label == "neutral":
        return None
    if rep.label == "good":
        return (f"⭐ Créateur à bon historique : {rep.tokens} tokens suivis, {rep.wins} à x2 ou plus, {rep.rugs} rug"
                + (f" — {E(rep.note)}" if rep.note and rep.pinned else ""))
    return f"🚫 Créateur sur liste noire : {rep.rugs} rug(s)"


def alert_text(mint: str, creator: str, m, committee=None, snap: dict | None = None, rep=None) -> str:
    sym, name = (snap or {}).get("symbol"), (snap or {}).get("name")
    title = f"<b>${E(str(sym))}</b> · {E(str(name))}" if sym else "<b>Token tout juste lancé</b>"
    L = ["🆕 <b>Nouveau lancement pump.fun : filtres de sécurité OK</b>", title, f"<code>{E(mint)}</code>", "",
         "📊 <b>Marché</b> (DexScreener)", *_market_lines(snap), "",
         "🔐 <b>Sécurité</b>",
         f"Droit de créer d'autres tokens (mint) : {_yes(m.mint_authority_revoked)}",
         f"Droit de geler les comptes (freeze) : {_yes(m.freeze_authority_revoked)}",
         f"Top 10 des holders (hors plus gros compte) : {pct(m.top10_pct, 1)}",
         f"Part du développeur : {pct(m.dev_pct, 1)}",
         f"Transactions dans le même bloc que la création : {m.same_slot_txs} (signal de bundlers/snipers)", "",
         "👤 <b>Développeur</b>", *_dev_lines(creator, m), *([_rep_line(rep)] if _rep_line(rep) else [])]
    if committee is not None:
        L += ["", f"🧠 <b>Comité IA : {E(committee.decision)}</b> (confiance {committee.confidence}/100)",
              E(committee.summary)]
        L += [f"✅ {E(x)}" for x in committee.reasons[:3]] + [f"⚠️ {E(x)}" for x in committee.risks[:3]]
        if committee.downgrades:
            L.append("Réserves du code : " + E("; ".join(committee.downgrades)))
    missing = []
    if not snap:
        missing.append("données de marché")
    if not m.dev_detail:
        missing.append("historique du développeur")
    if missing:
        L += ["", "❔ Non vérifié : " + ", ".join(missing)]
    links = [f"<a href=\"https://pump.fun/coin/{E(mint)}\">pump.fun</a>",
             f"<a href=\"{E(dex_link(mint))}\">DexScreener</a>"]
    links += [f"<a href=\"{E(u)}\">site</a>" for u in ((snap or {}).get("websites") or [])[:1]]
    links += [f"<a href=\"{E(u)}\">réseau</a>" for u in ((snap or {}).get("socials") or [])[:2]]
    L += ["", "🔗 " + " · ".join(links), "", DISCLAIMER]
    return "\n".join(L)


def update_text(mint: str, ok: bool, notes: list[str]) -> str:
    head = "✅ Toujours propre après revérification" if ok else "🚨 Revérification ÉCHOUÉE"
    body = "\n".join(f"- {E(x)}" for x in notes) or "- aucun signal d'alerte"
    return f"{head}\n<code>{E(mint)}</code>\n{body}"


def milestone_caption(symbol: str, mint: str, label: str, mult: float, entry: float, px: float,
                      age_min: float, best: float | None = None) -> str:
    up = label.startswith("x")
    lab = label if up else label.replace("%", " %")
    L = [f"{'🚀' if up else '🔻'} <b>{E(lab)}</b> — ${E(symbol)} (<b>{n(mult, 2)}x</b> actuellement)",
         f"Entrée {price(entry)} → {price(px)} après {duration(age_min * 60)}"]
    if best is not None and best > mult * 1.05:
        L.append(f"Plus haut atteint : {n(best, 2)}x")
    L.append(f"<code>{E(mint)}</code>")
    return "\n".join(L)


def final_caption(symbol: str, mint: str, best: float, last: float, hours: float) -> str:
    return (f"🏁 <b>Bilan final</b> — ${E(symbol)} après {n(hours, 0)} h\n"
            f"Plus haut : {n(best, 2)}x | Dernier : {n(last, 2)}x\n<code>{E(mint)}</code>")


def wallet_alert_text(tier: str, t, address: str, stats: dict, balance_sol: float | None,
                      snap: dict | None, vetted_at: float | None = None) -> str:
    whale = tier == "whale"
    icon = "🐋 Baleine vérifiée" if whale else "🧠 Wallet vérifié"
    verb = "ACHAT 🟢" if t.side == "buy" else "VENTE 🔴"
    sym = (snap or {}).get("symbol") or "?"
    L = [f"{icon} — <b>{verb}</b>", f"<b>{n(t.sol, 2)} SOL</b> sur ${E(str(sym))}"]
    if t.tokens > 0:
        L.append(f"Prix moyen de cette transaction : {n(t.sol / t.tokens, 8)} SOL par token (approx.)")
    L += [f"<code>{E(t.mint)}</code>", ""]
    if snap:
        L += ["📊 <b>Marché maintenant</b>", *_market_lines(snap), ""]
    bal = f" · solde {n(balance_sol, 0)} SOL" if balance_sol is not None else ""
    L += [f"👛 <b>Wallet</b> <a href=\"https://solscan.io/account/{E(address)}\">{E(_short(address))}</a>{bal}",
          ("Baleine : solde élevé et bilan vérifié." if whale else
           "Wallet vérifié : bilan rentable sur la durée, comportement de trader humain.")]
    if stats:
        best = stats.get("best_token_share")
        L += ["", "📈 <b>Bilan réel</b> (gains réalisés, en SOL)",
              f"Profit : {n(stats.get('realized_sol'), 1)} SOL | Rendement : {pct((stats.get('roi') or 0) * 100, 0, True)}",
              f"Réussite : {pct(stats.get('win_rate', 0) * 100)} sur {stats.get('closed_tokens', 0)} tokens clôturés",
              f"Historique analysé : {n(stats.get('span_days'), 0)} jours | "
              f"{n(stats.get('trades_per_day'), 1)} trades par jour",
              f"Durée de détention médiane : {duration(stats.get('median_hold_s'))}"]
        if best is not None:
            L.append(f"Son plus gros gain pèse {pct(best * 100)} de ses profits (pas un coup de chance unique)")
        L.append(f"Swaps lisibles par notre analyse : {pct(stats.get('coverage', 0) * 100)}")
        if stats.get("truncated"):
            L.append("⚠️ Historique tronqué : le bilan couvre seulement la partie lue.")
    if vetted_at:
        L.append(f"Vérifié il y a {duration(time.time() - vetted_at)}")
    L += ["", "Le mouvement d'un wallet est une information, pas une recommandation : tu entres après lui, "
              "il peut être en train de sortir, et les résultats passés ne se répètent pas.", DISCLAIMER]
    return "\n".join(L)


def good_creator_alarm_text(mint: str, creator: str, rep) -> str:
    best = f" | meilleur x{rep.best_mult:.1f}".replace(".", ",") if rep.best_mult else ""
    note = f"\nNote : {E(rep.note)}" if rep.note else ""
    return ("\n".join([
        "🔔 <b>Créateur à bon historique : nouveau lancement</b>",
        f"Créateur : <a href=\"https://solscan.io/account/{E(creator)}\">{E(_short(creator))}</a>",
        f"Token : <code>{E(mint)}</code>",
        f"Son bilan chez nous : {rep.tokens} tokens suivis | {rep.wins} à x2 ou plus | {rep.rugs} rug{best}",
    ]) + note + "\n\n⏳ <b>Pas encore passé par les filtres de sécurité.</b> Un bon historique ne garantit rien : "
        "attends l'analyse complète ou fais tes propres vérifications.\n"
        f"🔗 <a href=\"https://pump.fun/coin/{E(mint)}\">pump.fun</a> · <a href=\"{E(dex_link(mint))}\">DexScreener</a>"
        f"\n\n{DISCLAIMER}")
