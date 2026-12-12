from __future__ import annotations

import html
import json

import httpx

DISCLAIMER = "⚠️ Not financial advice. Filters reduce known risks, they do not remove them. Most new tokens go to zero."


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
                                                "disable_web_page_preview": True, **self._extra(reply_to, buttons, silent)})

    async def send_photo(self, png: bytes, caption: str, reply_to: int | None = None,
                         buttons: dict | None = None, silent: bool = False) -> int:
        return await self._call("sendPhoto", {"caption": caption, "parse_mode": "HTML",
                                              **self._extra(reply_to, buttons, silent)},
                                files={"photo": ("chart.png", png, "image/png")})

    async def send_animation(self, gif: bytes, reply_to: int | None = None, silent: bool = False) -> int:
        return await self._call("sendAnimation", self._extra(reply_to, None, silent),
                                files={"animation": ("milestone.gif", gif, "image/gif")})


def alert_text(mint: str, creator: str, m, committee=None) -> str:
    e = html.escape
    cm = ""
    if committee is not None:
        cm = (f"\n🧠 Committee: <b>{e(committee.decision)}</b> ({committee.confidence}/100)\n"
              f"{e(committee.summary)}\n"
              + "".join(f"+ {e(x)}\n" for x in committee.reasons[:2])
              + "".join(f"! {e(x)}\n" for x in committee.risks[:2]))
    return (
        "🆕 <b>New pump.fun launch passed filters</b>\n"
        f"Mint: <code>{e(mint)}</code>\n"
        f"Dev: <code>{e(creator)}</code>\n"
        f"Mint auth revoked: {m.mint_authority_revoked} | Freeze auth revoked: {m.freeze_authority_revoked}\n"
        f"Top10 (ex. largest account): {m.top10_pct:.1f}% | Dev: {m.dev_pct:.1f}%\n"
        f"Same-slot txs at creation: {m.same_slot_txs}\n"
        f"Dev history: {e(m.dev_history)}\n"
        f"{cm}"
        f"https://pump.fun/coin/{e(mint)}\n\n{DISCLAIMER}"
    )


def update_text(mint: str, ok: bool, notes: list[str]) -> str:
    head = "✅ Still clean after recheck" if ok else "🚨 Recheck FAILED"
    body = "\n".join(f"- {html.escape(n)}" for n in notes) or "- no flags"
    return f"{head}\nMint: <code>{html.escape(mint)}</code>\n{body}"


def milestone_caption(symbol: str, mint: str, label: str, mult: float, entry: float, price: float, age_min: float) -> str:
    e = html.escape
    return (f"{'🚀' if label.startswith('x') else '🔻'} <b>{e(label)}</b> — ${e(symbol)} "
            f"(<b>{mult:.2f}x</b> now)\n"
            f"Entry ${entry:.10g} → ${price:.10g} after {age_min:.0f} min\n"
            f"<code>{e(mint)}</code>")


def final_caption(symbol: str, mint: str, best: float, last: float, hours: float) -> str:
    e = html.escape
    return (f"🏁 <b>Final</b> — ${e(symbol)} after {hours:g}h\n"
            f"Best: {best:.2f}x | Last: {last:.2f}x\n<code>{e(mint)}</code>")


def _short(a: str) -> str:
    return f"{a[:4]}…{a[-4:]}"


def wallet_alert_text(tier: str, t, address: str, stats: dict, balance_sol: float | None, snap: dict | None) -> str:
    e = html.escape
    icon = "🐋 Whale" if tier == "whale" else "🧠 Smart wallet"
    verb = "BOUGHT 🟢" if t.side == "buy" else "SOLD 🔴"
    sym = (snap or {}).get("symbol") or "?"
    lines = [f"{icon} {verb}",
             f"<b>{t.sol:.2f} SOL</b> of ${e(str(sym))}",
             f"Token: <code>{e(t.mint)}</code>"]
    if snap:
        mc, liq = snap.get("market_cap"), snap.get("liquidity_usd")
        lines.append(f"MC: {('$%.0f' % mc) if mc else 'n/a'} | Liq: {('$%.0f' % liq) if liq else 'n/a'}")
    lines.append(f"Wallet: <a href=\"https://solscan.io/account/{e(address)}\">{e(_short(address))}</a>"
                 + (f" | balance {balance_sol:,.0f} SOL" if balance_sol is not None else ""))
    if stats:
        lines.append(f"Track record (realized, SOL): {stats.get('realized_sol', 0):+.1f} | "
                     f"win {stats.get('win_rate', 0):.0%} | {stats.get('closed_tokens', 0)} tokens | "
                     f"{stats.get('span_days', 0):.0f}d")
    lines.append("\nA wallet's move is information, not a recommendation: you enter after it, it may be exiting, "
                 "and past results do not repeat. " + DISCLAIMER)
    return "\n".join(lines)
