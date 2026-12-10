import asyncio
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest

from telegram_reporter import DeliveryError, format_event, journal, report, summary


class TelegramReporterTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.database = Path(self.temp.name) / "journal.db"
        self.cursor = Path(self.temp.name) / "reporter.cursor"
        self.db = sqlite3.connect(self.database)
        self.addCleanup(self.db.close)
        self.db.executescript(
            "CREATE TABLE events (id INTEGER PRIMARY KEY, ts REAL, body TEXT);"
            "CREATE TABLE positions (mint TEXT PRIMARY KEY, body TEXT);"
        )

    def add_event(self, data):
        cursor = self.db.execute(
            "INSERT INTO events(ts, body) VALUES(?, ?)", (time.time(), json.dumps(data))
        )
        self.db.commit()
        return cursor.lastrowid

    async def test_failed_delivery_does_not_skip_event_and_restart_keeps_cursor(self):
        first = self.add_event({"kind": "alert", "error": "Incident réseau"})
        second = self.add_event({"kind": "position", "remaining": 500})
        outbound = []
        complete = asyncio.Event()

        async def send(message):
            outbound.append(message)
            if len(outbound) == 1:
                self.assertFalse(self.cursor.exists())
                raise DeliveryError(503)
            if len(outbound) == 2:
                self.assertFalse(self.cursor.exists())
            if len(outbound) == 3:
                self.assertEqual(self.cursor.read_text(), str(first))
                # Independent writer can commit while outbound delivery is in progress.
                self.db.execute("INSERT INTO positions VALUES ('mint', '{}')")
                self.db.commit()
            if message.startswith("BILAN"):
                complete.set()

        task = asyncio.create_task(report(self.database, self.cursor, "paper", send, interval=0.01))
        try:
            await asyncio.wait_for(complete.wait(), 1)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(self.cursor.read_text(), str(second))
        self.assertEqual(outbound[0], outbound[1])
        self.assertIn(f"#{second}", outbound[2])

        async def send_after_restart(message):
            self.assertTrue(message.startswith("BILAN"))
            raise asyncio.CancelledError

        with self.assertRaises(asyncio.CancelledError):
            await report(self.database, self.cursor, "paper", send_after_restart)

    async def test_journal_rejects_writes(self):
        with journal(self.database) as reader:
            with self.assertRaisesRegex(sqlite3.OperationalError, "readonly"):
                reader.execute("DELETE FROM events")

    async def test_exact_pnl_supports_partial_sales(self):
        self.db.executemany("INSERT INTO positions VALUES (?, ?)", [
            ("open", json.dumps({
                "remaining": 500, "initial": 1000, "realized_pnl_lamports": 1,
            })),
            ("closed", json.dumps({"remaining": 0, "cash": -2})),
        ])
        self.add_event({"kind": "receipt", "side": "sell", "ack_ms": 190, "fee_lamports": 12})
        self.add_event({"kind": "receipt", "side": "sell", "ack_ms": 202, "fee_lamports": 88})
        text = summary(self.database, "paper", time.time())
        self.assertIn("clôturées : -0.000000002 SOL", text)
        self.assertIn("ouvertes : +0.000000001 SOL", text)
        self.assertIn("P95 202.0", text)
        self.assertIn("+0.000000100 SOL", text)
        message = format_event("paper", 1, json.dumps({
            "kind": "position", "side": "sell", "realized_pnl_lamports": 10**20 + 1,
        }))
        self.assertIn("+100000000000.000000001 SOL", message)
