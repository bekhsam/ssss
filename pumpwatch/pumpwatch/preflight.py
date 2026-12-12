"""Checks the Telegram side before the first run: python -m pumpwatch.preflight [--post-test]"""
from __future__ import annotations

import os
import sys

import httpx

from .config import load_dotenv

RECOMMENDED_DESCRIPTION = (
    "Alertes Solana en temps réel 🚀\n"
    "🤖 Comité IA • 🔎 Filtres anti-rug • 📊 Suivi public de chaque appel\n"
    "Gains ET pertes publiés. Pas un conseil financier. VIP bientôt."
)


def check_member(m: dict) -> tuple[list[str], list[str]]:
    """(problems, warnings) from a getChatMember result for the bot. Field names per Bot API docs."""
    bad, warn = [], []
    if m.get("status") != "administrator":
        return [f"bot is '{m.get('status')}', must be administrator"], []
    for field, label in (("can_post_messages", "Post messages"), ("can_edit_messages", "Edit messages")):
        if not m.get(field):
            bad.append(f"missing right: {label}")
    if m.get("can_restrict_members"):
        warn.append("bot can ban users: not needed, turn 'Ban Users' off (least privilege)")
    if m.get("can_change_info"):
        warn.append("bot can change channel info: not needed unless you want it to set the description")
    return bad, warn


def check_chat(c: dict, expected_username: str) -> tuple[list[str], list[str]]:
    bad, warn = [], []
    if c.get("type") != "channel":
        bad.append(f"chat type is '{c.get('type')}', expected channel")
    if (c.get("username") or "").lower() != expected_username.lower():
        bad.append(f"channel username is '{c.get('username')}', .env says '{expected_username}'")
    if c.get("has_protected_content"):
        warn.append("'Restrict Saving Content' is ON: subscribers cannot forward posts, which blocks organic growth")
    if (c.get("description") or "").strip() == "":
        warn.append("channel has no description")
    return bad, warn


def _api(token: str, method: str, **params) -> dict:
    r = httpx.post(f"https://api.telegram.org/bot{token}/{method}", json=params, timeout=20)
    j = r.json()
    if not j.get("ok"):
        raise SystemExit(f"{method} failed: {j.get('description')}")
    return j["result"]


def main() -> None:
    load_dotenv()
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN", ""), os.environ.get("TELEGRAM_CHAT_ID", "")
    user = os.environ.get("TELEGRAM_CHANNEL_USERNAME", "").lstrip("@")
    if not (token and chat and user):
        raise SystemExit("TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID and TELEGRAM_CHANNEL_USERNAME must be set")
    me = _api(token, "getMe")
    print(f"bot: @{me.get('username')}")
    info = _api(token, "getChat", chat_id=chat)
    member = _api(token, "getChatMember", chat_id=chat, user_id=me["id"])
    bad, warn = [], []
    for fn, arg in ((check_chat, (info, user)), (check_member, (member,))):
        b, w = fn(*arg)
        bad += b
        warn += w
    for x in bad:
        print("PROBLEM:", x)
    for x in warn:
        print("warning:", x)
    if "--post-test" in sys.argv and not bad:
        mid = _api(token, "sendMessage", chat_id=chat, text="✅ pumpwatch test message (deleted right away)",
                   disable_notification=True)["message_id"]
        _api(token, "deleteMessage", chat_id=chat, message_id=mid)
        print("test message posted and deleted")
    print("OK" if not bad else "NOT READY")
    raise SystemExit(1 if bad else 0)


if __name__ == "__main__":
    main()
