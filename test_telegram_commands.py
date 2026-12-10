from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest

from telegram_commands import Mailbox, authenticated_args
from telegram_reporter import reporting_period


class TelegramCommandsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.mailbox = Mailbox(Path(self.temp.name) / "mailbox.db")

    def test_only_recent_private_messages_from_configured_user(self):
        message = {
            "date": 1000, "from": {"id": 13}, "chat": {"type": "private", "id": 12},
            "text": "/sellall",
        }
        args = authenticated_args({"message": message}, "12", "13", 1020)
        self.assertEqual(args, ["/sellall"])
        self.assertIsNone(authenticated_args({"message": message}, "12", "14", 1020))
        self.assertIsNone(authenticated_args({"message": message}, "11", "13", 1020))
        self.assertIsNone(authenticated_args({"message": message}, "12", "13", 1121))
        self.assertIsNone(authenticated_args({"edited_message": message}, "12", "13", 1020))
        message["chat"]["type"] = "group"
        self.assertIsNone(authenticated_args({"message": message}, "12", "13", 1020))

    def test_sellall_confirmation_is_durable_one_time_and_expiring(self):
        read = lambda command: command
        self.mailbox.persist(1, ["/sellall"], read, 1000)
        self.assertIn("90 secondes", self.mailbox.reply()[1])
        with self.mailbox.open() as db:
            code = self.mailbox.state(db, "sellall_code")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM commands").fetchone(), (0,))
        self.mailbox.delivered(1)
        restarted = Mailbox(self.mailbox.path)
        restarted.persist(2, ["/sellall", "incorrect"], read, 1030)
        restarted.persist(3, ["/sellall", code], read, 1089)
        restarted.persist(3, ["/sellall", code], read, 1089)
        restarted.persist(4, ["/sellall", code], read, 1089)
        restarted.persist(5, ["/sellall"], read, 1100)
        with restarted.open() as db:
            expired = restarted.state(db, "sellall_code")
        restarted.persist(6, ["/sellall", expired], read, 1190)
        with restarted.open() as db:
            self.assertEqual(db.execute("SELECT update_id, command FROM commands").fetchall(), [(3, "sellall")])
        self.assertEqual(restarted.offset(), 7)

    def test_pause_resume_and_unauthorized_update_advance_durable_offset(self):
        for number, args in enumerate([None, ["/pause"], ["/resume"]], 1):
            self.mailbox.persist(number, args, str, 1000)
        with self.mailbox.open() as db:
            self.assertEqual(
                db.execute("SELECT update_id, command FROM commands ORDER BY id").fetchall(),
                [(2, "pause"), (3, "resume")],
            )
            self.assertEqual(db.execute("SELECT COUNT(*) FROM telegram_replies").fetchone(), (2,))
        self.assertEqual(self.mailbox.offset(), 4)

    def test_completed_calendar_periods(self):
        now = datetime(2024, 3, 5, 23, tzinfo=timezone.utc).timestamp()
        days = lambda dates: tuple(str(date.date()) for date in dates)
        self.assertEqual(days(reporting_period("monthly", now)), ("2024-02-01", "2024-03-01"))
        self.assertEqual(days(reporting_period("weekly", now)), ("2024-02-26", "2024-03-04"))
        self.assertEqual(days(reporting_period("daily", now)), ("2024-03-04", "2024-03-05"))
