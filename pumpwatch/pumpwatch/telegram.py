from __future__ import annotations

import html

import httpx

DISCLAIMER = "⚠️ Not financial advice. Filters reduce known risks, they do not remove them. Most new tokens go to zero."


class Telegram:
    def __init__(self, token: str, chat_id: str) -> None:
        self._url = f"https://api.telegram.org/bot{token}/sendMessage"
        self._chat = chat_id
        self._http = httpx.AsyncClient(timeout=15)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def send(self, text: str) -> None:
        r = await self._http.post(
            self._url,
            json={"chat_id": self._chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True},
        )
        r.raise_for_status()


def alert_text(mint: str, creator: str, m) -> str:
    e = html.escape
    return (
        "🆕 <b>New pump.fun launch passed filters</b>\n"
        f"Mint: <code>{e(mint)}</code>\n"
        f"Dev: <code>{e(creator)}</code>\n"
        f"Mint auth revoked: {m.mint_authority_revoked} | Freeze auth revoked: {m.freeze_authority_revoked}\n"
        f"Top10 (ex. largest account): {m.top10_pct:.1f}% | Dev: {m.dev_pct:.1f}%\n"
        f"Same-slot txs at creation: {m.same_slot_txs}\n"
        f"Dev history: {e(m.dev_history)}\n"
        f"https://pump.fun/coin/{e(mint)}\n\n{DISCLAIMER}"
    )


def update_text(mint: str, ok: bool, notes: list[str]) -> str:
    head = "✅ Still clean after recheck" if ok else "🚨 Recheck FAILED"
    body = "\n".join(f"- {html.escape(n)}" for n in notes) or "- no flags"
    return f"{head}\nMint: <code>{html.escape(mint)}</code>\n{body}"
