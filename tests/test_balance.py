"""Тому, у кого есть расклад, нигде не предлагаем платить."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from app import db as dbm
from app.deck import draw

try:
    from app import api
    from app import bot as tg
except ImportError:  # aiogram или fastapi не установлены
    api = tg = None


@unittest.skipUnless(tg, "нужны aiogram и fastapi")
class Balance(unittest.TestCase):
    def setUp(self):
        self.db = dbm.DB(":memory:", 20)
        self.db.touch_user(7, "Аня")

    def spend_free(self):
        self.db.create_reading(7, "one", "вопрос", draw("one"))

    def test_text(self):
        self.assertNotIn("⭐", tg.balance_text(self.db, 7))
        self.spend_free()
        self.assertIn("20 ⭐", tg.balance_text(self.db, 7))
        self.db.grant(7, 2)
        text = tg.balance_text(self.db, 7)
        self.assertIn("доступно раскладов: 2", text)
        self.assertNotIn("⭐", text)

    def test_invoice_only_when_nothing_left(self):
        asked = []

        async def invoice(price):
            asked.append(price)
            return "link"
        with tempfile.TemporaryDirectory() as d:
            cfg = NS(dev=False, db_path=Path(d) / "t.db", bot_token="t", admin_ids=set())
            app = api.create_app(cfg, self.db, invoice)
            route = next(r for r in app.routes if getattr(r, "path", "") == "/api/invoice")
            func = getattr(route.endpoint, "__wrapped__", route.endpoint)

            def call():
                return asyncio.run(func(user=self.db.user(7)))
            self.assertTrue(call()["available"])
            self.spend_free()
            self.assertEqual(call()["link"], "link")
            self.db.grant(7, 1)
            self.assertTrue(call()["available"])
        self.assertEqual(asked, [20])


if __name__ == "__main__":
    unittest.main()
