"""Новогодний подарок: расклад на 2027 год."""
import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from app import db as dbm
from app import llm, share
from app.deck import SPREADS, YEAR, draw

try:
    from app import api
    from app import bot as tg
except ImportError:  # aiogram или fastapi не установлены
    api = tg = None

JAN = "[1] Январь.\n[ИТОГ] Шаг."
REST = "\n".join(f"[{i}] Месяц {i}." for i in range(1, 12)) + "\n[ИТОГ] Главное."


class Store(unittest.TestCase):
    def setUp(self):
        self.db = dbm.DB(":memory:", 20)
        self.db.touch_user(7, "Аня")

    def open(self, uid=7):
        return self.db.open_year(uid, draw("year"))

    def test_twelve_cards_once(self):
        r = self.open()
        self.assertEqual([c["position"] for c in r["cards"]], YEAR["positions"])
        self.assertEqual(len({c["id"] for c in r["cards"]}), 12)
        self.assertEqual(self.open(), r)
        self.assertEqual([x["id"] for x in self.db.history(7)], [r["id"]])
        self.assertNotIn("year", SPREADS)

    def test_daily_reading_untouched(self):
        self.open()
        self.assertTrue(self.db.free_left(self.db.user(7)))
        self.assertEqual(self.db.create_reading(7, "one", "вопрос", draw("one"))["source"], "free")

    def test_payment_and_refund(self):
        self.open()
        self.assertFalse(self.db.year_paid(7))
        self.assertTrue(self.db.add_payment("y", 7, 70, "year"))
        self.assertFalse(self.db.add_payment("y", 7, 70, "year"))
        self.assertTrue(self.db.year_paid(7))
        self.assertEqual(self.db.user(7)["credits"], 0)
        self.db.grant(7, 1)
        self.db.mark_refunded("y")
        self.assertFalse(self.db.year_paid(7))
        self.assertEqual(self.db.user(7)["credits"], 1)  # возврат подарка не трогает обычные расклады

    def test_ordinary_payment_does_not_open_year(self):
        self.open()
        self.db.add_payment("c", 7, 20)
        self.assertFalse(self.db.year_paid(7))

    def test_price_and_stats(self):
        self.db.set_year_conf(99, False)
        self.assertEqual(self.db.year_conf(), {"price": 99, "on": False})
        self.assertEqual(self.db.price, 20)
        self.db.touch_user(8)
        self.open(), self.open(8)
        self.db.add_payment("y", 8, 99, "year")
        self.db.add_payment("c", 7, 20)
        self.assertEqual(self.db.year_stats(), {"opened": 2, "paid": 1, "stars": 99})

    def test_gift_gives_no_referral_award(self):
        self.db.register(9, "Друг", "", 7, "ref")
        self.open(9)
        self.assertEqual(self.db.user(7)["credits"], 0)
        self.db.create_reading(9, "one", "вопрос", draw("one"))
        self.assertGreater(self.db.user(7)["credits"], 0)

    def test_old_base_upgraded(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "t.db"
            c = sqlite3.connect(path)
            c.executescript("""CREATE TABLE payments(charge_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
              stars INTEGER NOT NULL, refunded INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL);
              INSERT INTO payments VALUES('old',7,20,0,'2026-12-27');""")
            c.close()
            db = dbm.DB(path, 20)
            self.assertEqual(db.payment("old")["kind"], "reading")
            db.set_year_conf(55, True)
            db.c.close()
            db = dbm.DB(path, 20)
            self.assertEqual(db.year_conf()["price"], 55)  # перезапуск цену не сбрасывает
            db.c.close()

    def test_share_picture_shows_january_only(self):
        r = self.open()
        r["cards"] = r["cards"][:1]
        self.assertIn("Январь", share.caption(r, "Итог.", False))
        self.assertTrue(share.render(r, "my_bot"))


class Text(unittest.TestCase):
    cfg = NS(dev=False, ai_key="k", ai_url="u", ai_model="m")

    def test_january_request_hides_other_months(self):
        text = llm.year_messages({"cards": draw("year")}, False)[1]["content"]
        self.assertIn("[1] Январь", text)
        self.assertNotIn("Февраль", text)

    def test_missing_month_asked_again(self):
        answers = [("[1] Один.\n[ИТОГ] Всё.", None), (REST, None)]
        with mock.patch.object(llm, "_post", side_effect=lambda *a: answers.pop(0)):
            text = asyncio.run(llm.interpret_year(self.cfg, {"cards": draw("year")}, True))
        self.assertEqual(text, REST)
        with mock.patch.object(llm, "_post", return_value=("Без разделов", None)):
            with self.assertRaises(llm.LLMError):
                asyncio.run(llm.interpret_year(self.cfg, {"cards": draw("year")}, True))


@unittest.skipUnless(api, "нужны aiogram и fastapi")
class Server(unittest.TestCase):
    def setUp(self):
        self.db = dbm.DB(":memory:", 20)
        self.db.touch_user(7, "Аня")
        self.invoices, self.asked = [], []

        async def invoice(price, kind="reading"):
            self.invoices.append((price, kind))
            return "link"
        cfg = NS(dev=False, db_path=Path("t.db"), bot_token="t", admin_ids=set(), ai_key="k", ai_url="u", ai_model="m")
        self.app = api.create_app(cfg, self.db, invoice)

        def post(url, key, body):
            rest = "Февраль" in body["messages"][1]["content"]
            self.asked.append("rest" if rest else "january")
            return (REST if rest else JAN), {"in": 1, "out": 1, "cost": 0.1}
        p = mock.patch.object(llm, "_post", post)
        p.start()
        self.addCleanup(p.stop)

    def call(self, path, method="POST", **kw):
        route = next(r for r in self.app.routes if getattr(r, "path", "") == path and method in r.methods)
        func = getattr(route.endpoint, "__wrapped__", route.endpoint)
        return asyncio.run(func(user={**self.db.user(7), "admin": False}, **kw))

    def test_whole_way(self):
        r = self.call("/api/year")
        real = self.db.reading(r["id"], 7)["cards"]
        self.assertIn("id", r["cards"][0])
        self.assertTrue(all(c == {"position": c["position"], "locked": True} for c in r["cards"][1:]))
        r = self.call("/api/readings/{rid}/interpret", rid=r["id"])
        self.assertEqual((r["first"]["text"], r["months"]), ("Январь.", None))
        self.call("/api/readings/{rid}/interpret", rid=r["id"])
        self.assertEqual(self.asked, ["january"])  # до оплаты платные месяцы не толкуются
        self.db.set_year_conf(88, True)
        self.assertEqual(self.call("/api/year/invoice")["link"], "link")
        self.assertEqual(self.invoices, [(88, "year")])
        self.db.add_payment("y", 7, 88, "year")
        self.assertTrue(self.call("/api/year/invoice")["available"])
        r = self.call("/api/readings/{rid}/interpret", rid=r["id"])
        self.assertEqual(r["cards"], real)  # после оплаты открылись те же карты
        self.assertEqual((len(r["months"]["cards"]), r["months"]["summary"]), (11, "Главное."))
        self.call("/api/readings/{rid}/interpret", rid=r["id"])
        self.assertEqual(self.asked, ["january", "rest"])
        self.db.mark_refunded("y")
        r = self.call("/api/year")
        self.assertIsNone(r["months"])
        self.assertTrue(r["cards"][5]["locked"])

    def test_history_hides_cards(self):
        self.call("/api/year")
        self.assertTrue(self.call("/api/readings", "GET")[0]["cards"][11]["locked"])

    def test_switched_off(self):
        self.db.set_year_conf(70, False)
        with self.assertRaises(api.HTTPException):
            self.call("/api/year")
        self.db.open_year(7, draw("year"))
        self.assertEqual(len(self.call("/api/year")["cards"]), 12)  # уже открытый никуда не делся


if __name__ == "__main__":
    unittest.main()
