"""«Поделиться», рефералка и расходы на нейросеть."""
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from PIL import Image

from app import db as dbm
from app import llm, share
from app.deck import SPREADS, draw

try:
    from app import bot as tg
except ImportError:  # aiogram не установлен
    tg = None


def reading(spread="three", question="Секретный вопрос?", rid=1):
    return {"id": rid, "spread": spread, "question": question, "cards": draw(spread)}


class Caption(unittest.TestCase):
    def test_limit(self):
        for spread in SPREADS:
            for summary in ("Длинное предложение про карты. " * 200, "😀" * 3000, "безпробелов" * 500, ""):
                text = share.caption(reading(spread, "😀" * 500), summary, True)
                self.assertLessEqual(share.size(text), share.CAPTION_LIMIT)

    def test_question_hidden_by_default_choice(self):
        r = reading()
        self.assertNotIn("Секретный", share.caption(r, "Итог.", False))
        self.assertIn("Секретный", share.caption(r, "Итог.", True))

    def test_cards_and_summary(self):
        r = reading()
        r["cards"][0].update(id="major_00_fool", reversed=True)
        text = share.caption(r, "Всё сложится.", False)
        self.assertIn("Прошлое: Шут, перевёрнутая", text)
        self.assertIn("Всё сложится.", text)

    def test_cut_by_sentence(self):
        self.assertEqual(share.shorten("Первое предложение. Второе предложение.", 30), "Первое предложение.")


class Picture(unittest.TestCase):
    def test_size_and_format(self):
        for spread in SPREADS:
            img = Image.open(io.BytesIO(share.render(reading(spread), "my_bot")))
            self.assertEqual((img.size, img.format), ((1080, 1350), "JPEG"))

    def test_cache(self):
        with tempfile.TemporaryDirectory() as d:
            r = reading()
            share.cached(Path(d), r, "my_bot")
            with mock.patch.object(share, "render") as again:
                share.cached(Path(d), r, "my_bot")
            again.assert_not_called()

    def test_token_differs(self):
        self.assertNotEqual(share.token("a", 1), share.token("a", 2))
        self.assertNotEqual(share.token("a", 1), share.token("b", 1))


class Referral(unittest.TestCase):
    def setUp(self):
        self.db = dbm.DB(":memory:", 25)
        self.db.register(1, "Первый")

    def invited(self, uid):
        return next(u["invited"] for u in self.db.users() if u["id"] == uid)

    def test_new_user_counted_once(self):
        self.db.register(2, "Друг", "", 1)
        self.db.register(2, "Друг", "", 1)
        self.assertEqual(self.invited(1), 1)

    def test_not_self_not_old_not_unknown(self):
        self.db.register(3, "Сам", "", 3)
        self.db.register(4, "Старый")
        self.db.register(4, "Старый", "", 1)
        self.db.register(5, "Чужая ссылка", "", 999)
        self.assertEqual([self.db.user(i)["referrer"] for i in (3, 4, 5)], [None] * 3)

    def test_first_referrer_stays(self):
        self.db.register(6, "Второй")
        self.db.register(2, "Друг", "", 1)
        self.db.register(2, "Друг", "", 6)
        self.assertEqual(self.db.user(2)["referrer"], 1)

    @unittest.skipUnless(tg, "нужен aiogram")
    def test_parse(self):
        self.assertEqual(tg.parse_ref("ref_123"), (123, "ref"))
        self.assertEqual(tg.parse_ref("share_123"), (123, "share"))
        for bad in (None, "", "ref_", "ref_abc", "ref_1;2", "x_1", "ref_" + "9" * 30):
            self.assertEqual(tg.parse_ref(bad), (None, ""))

    def test_old_database_upgraded(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "old.db"
            c = sqlite3.connect(path)
            c.executescript("""CREATE TABLE users(id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '',
              username TEXT NOT NULL DEFAULT '', credits INTEGER NOT NULL DEFAULT 0,
              last_free TEXT NOT NULL DEFAULT '', created TEXT NOT NULL);
              INSERT INTO users(id,name,credits,created) VALUES(9,'Давний',3,'2026-12-27');""")
            c.close()
            for _ in range(2):  # второй запуск тоже не должен падать
                db = dbm.DB(path, 25)
                self.assertEqual(db.user(9)["credits"], 3)
                db.c.close()


class Money(unittest.TestCase):
    def setUp(self):
        self.db = dbm.DB(":memory:", 25)

    def test_exact_cost_wins_over_prices(self):
        self.db.set_token_prices(26, 100)
        self.db.add_usage(1, "m", {"in": 1_000_000, "out": 0, "cost": None})
        self.db.add_usage(2, "m", {"in": 1_000_000, "out": 500_000, "cost": 0.5})
        m = self.db.money()["today"]
        self.assertAlmostEqual(m["rub"], 26.5)
        self.assertEqual((m["readings"], m["estimated"], m["tokens_out"]), (2, 1, 500_000))

    def test_periods(self):
        real = dbm.now()
        for days, cost in ((0, 1), (29, 10), (30, 100)):
            with mock.patch.object(dbm, "now", lambda: real - dbm.timedelta(days=days)):
                self.db.add_usage(days, "m", {"in": 1, "out": 1, "cost": cost})
                self.db.add_payment(f"c{days}", 7, cost)
        m = self.db.money()
        self.assertEqual([m[k]["rub"] for k in ("today", "month", "all")], [1, 11, 111])
        self.assertEqual([m[k]["stars"] for k in ("today", "month", "all")], [1, 11, 111])

    def test_usage_from_answer(self):
        self.assertEqual(llm.parse_usage({"usage": {"prompt_tokens": 5, "completion_tokens": 7, "cost_rub": 0.02}}),
                         {"in": 5, "out": 7, "cost": 0.02})
        self.assertIsNone(llm.parse_usage({}))

    def test_key_not_sent_to_other_service(self):
        with mock.patch("urllib.request.urlopen") as m:
            for url in ("https://example.com/v1", "https://api.proxyapi.ru.evil.com/v1"):
                self.assertIsNone(llm.get_balance(NS(ai_url=url, ai_key="k")))
        m.assert_not_called()


if __name__ == "__main__":
    unittest.main()
