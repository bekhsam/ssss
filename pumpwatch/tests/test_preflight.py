import os

from pumpwatch.config import load_dotenv
from pumpwatch.preflight import check_chat, check_member


def test_member_from_screenshot_setup():
    m = {"status": "administrator", "can_post_messages": True, "can_edit_messages": True,
         "can_delete_messages": True, "can_restrict_members": True, "can_change_info": False}
    bad, warn = check_member(m)
    assert bad == [] and len(warn) == 1 and "ban" in warn[0]


def test_member_missing_rights_and_not_admin():
    assert check_member({"status": "member"})[0]
    assert check_member({"status": "administrator", "can_post_messages": True})[0] == ["missing right: Edit messages"]


def test_chat_checks():
    bad, warn = check_chat({"type": "channel", "username": "WalletWatchPro", "has_protected_content": True,
                            "description": ""}, "walletwatchpro")
    assert bad == [] and len(warn) == 2
    assert check_chat({"type": "supergroup", "username": "x"}, "y")[0]


def test_dotenv_loader(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("# c\nA_KEY=1\nEMPTY=\nQUOTED=\"hi\"\nKEEP=file\n")
    monkeypatch.setenv("KEEP", "real")
    for k in ("A_KEY", "EMPTY", "QUOTED"):
        monkeypatch.delenv(k, raising=False)
    load_dotenv(str(f))
    assert os.environ["A_KEY"] == "1" and os.environ["QUOTED"] == "hi" and os.environ["KEEP"] == "real"
    assert "EMPTY" not in os.environ
    for k in ("A_KEY", "QUOTED"):
        os.environ.pop(k, None)
