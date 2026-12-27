"""Автопосты: расписание, защита от повторов, подписи."""
import asyncio
import io
import re
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace as NS
from unittest import mock

from PIL import Image

from app import db as dbm
from app import llm, posts, share

CHOICE = "[1] Первое.\n[2] Второе <b>.\n[3] Третье."


class Schedule(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 28, 8, 0, tzinfo=dbm.MSK)
        self.db = dbm.DB(":memory:", 25)
        self.sent, self.fail, self.text = [], None, "Хороший день."

        async def send(chat, image, words):
            if self.fail:
                raise self.fail
            self.sent.append((chat, words))
            return 1

        async def name():
            return "my_bot"

        async def complete(cfg, messages, on_usage):
            on_usage({"in": 10, "out": 10, "cost": 0.1})
            if isinstance(self.text, Exception):
                raise self.text
            return CHOICE if "Выбери карту" in messages[1]["content"] else self.text
        self.make = lambda: posts.Posts(NS(ai_model="m"), self.db, send, name)
        for p in (mock.patch.object(dbm, "now", lambda: self.now), mock.patch.object(llm, "complete", complete),
                  mock.patch.object(posts, "picture", lambda *a: b"jpg")):
            p.start()
            self.addCleanup(p.stop)
        self.p = self.make()
        self.p.save("@chan", True, "09:00", False, "19:00")

    def step(self, h, m=0, p=None):
        self.now = self.now.replace(hour=h, minute=m)
        asyncio.run((p or self.p).step())
        return len(self.sent)

    def test_once_a_day_even_after_restart(self):
        self.assertEqual([self.step(8, 59), self.step(9), self.step(9, 1), self.step(9, 2, self.make())], [0, 1, 1, 1])
        self.now += timedelta(days=1)
        self.assertEqual(self.step(9), 2)
        self.assertEqual(self.sent[0][0], "@chan")

    def test_late_start(self):
        self.assertEqual(self.step(12, 30), 0)
        self.now += timedelta(days=1)
        self.assertEqual(self.step(11, 30), 1)

    def test_no_post_at_the_moment_of_saving(self):
        self.now = self.now.replace(hour=10)
        self.p.save("@chan", True, "09:00", True, "19:00")
        self.assertEqual([self.step(10), self.step(19)], [0, 1])
        self.p.save("@chan", True, "09:00", True, "20:00")   # вечерний сегодня уже был
        self.assertEqual(self.step(20), 1)

    def test_time_moved_later_same_day(self):
        self.now = self.now.replace(hour=10)
        self.p.save("@chan", True, "09:00", False, "19:00")
        self.p.save("@chan", True, "11:00", False, "19:00")
        self.assertEqual(self.step(11), 1)

    def test_off_or_no_channel(self):
        self.p.save("", True, "09:00", True, "19:00")
        self.assertEqual(self.step(9), 0)
        self.p.save("@chan", False, "10:00", False, "19:00")
        self.assertEqual(self.step(10), 0)

    def test_refused_is_repeated_unknown_is_not(self):
        with self.assertLogs("tarot.posts"):
            self.fail = posts.NotSent("нет прав")
            self.step(9)
            self.assertIn("нет прав", self.p.view()["error"])
            self.fail = None
            self.assertEqual([self.step(9, 5), self.step(9, 11)], [0, 1])
            self.now += timedelta(days=1)
            self.fail = OSError("обрыв связи")               # пост мог дойти, второй раз не шлём
            self.step(9)
            self.fail = None
            self.assertEqual(self.step(9, 30), 1)

    def test_llm_failure_does_not_post(self):
        self.text = llm.LLMError("сбой")
        with self.assertLogs("tarot.posts"):
            self.assertEqual(self.step(9), 0)
        self.text = "Готово."
        self.assertEqual(self.step(9, 11), 1)

    def test_rubrics_alternate_and_cards_differ(self):
        self.p.save("@chan", True, "09:00", True, "19:00")
        for _ in range(8):
            self.step(9)
            self.step(19)
            self.now += timedelta(days=1)
        kinds = [r["kind"] for r in self.db.all("SELECT kind FROM posts WHERE slot='evening' ORDER BY day")]
        self.assertEqual({tuple(kinds[i:i + 2]) for i in (0, 2, 4, 6)}, {tuple(kinds[:2])})
        self.assertEqual(set(kinds), {"choice", "lesson"})
        cards = ",".join(r["cards"] for r in self.db.all("SELECT cards FROM posts")).split(",")
        self.assertEqual(len(cards), len(set(cards)))

    def test_cost_separate_from_readings(self):
        self.step(9)
        self.db.add_usage(5, "m", {"in": 1, "out": 1, "cost": 0.5})
        m = self.db.money()["all"]
        self.assertEqual((m["readings"], round(m["posts_rub"], 2), round(m["rub"], 2)), (1, 0.1, 0.6))

    def test_channel_visitors(self):
        self.db.register(5, "Гость", "", None, "channel")
        self.db.register(5, "Гость", "", None, "channel")
        self.assertEqual(self.p.view()["came"], 1)


class Text(unittest.TestCase):
    day = datetime(2026, 12, 28).date()

    def test_limits_and_escape(self):
        long = "Очень длинное предложение про карту <дня> & судьбу. " * 80
        for kind, cards, text in (("card", ["major_10_wheel_of_fortune"], long), ("lesson", ["pentacles_08_eight"], long),
                                  ("choice", ["pentacles_08_eight"] * 3, f"[1] {long}\n[2] {long}\n[3] {long}")):
            words = posts.caption(kind, cards, text, self.day)
            plain = re.sub(r"</?(b|tg-spoiler)>", "", words)
            self.assertNotIn("<", plain)
            self.assertLessEqual(share.size(plain.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")), 1024)

    def test_choice_needs_three(self):
        with self.assertRaises(ValueError):
            posts.caption("choice", ["cups_01_ace"] * 3, "[1] а\n[2] б", self.day)

    def test_paragraphs_and_markdown(self):
        self.assertEqual(posts.fit("**Раз.**\n\nДва.", 100), "Раз.\n\nДва.")

    def test_time(self):
        self.assertEqual([posts.clean_time(t) for t in ("9:05", "09.05", " 23:59 ")], ["09:05", "09:05", "23:59"])
        for bad in ("24:00", "9", "", "12:60"):
            with self.assertRaises(ValueError):
                posts.clean_time(bad)

    def test_picture(self):
        for kind, cards in (("card", ["major_00_fool"]), ("lesson", ["cups_01_ace"]), ("choice", ["cups_01_ace"] * 3)):
            self.assertEqual(Image.open(io.BytesIO(posts.picture(kind, cards, self.day, "my_bot"))).size, (1080, 1350))


if __name__ == "__main__":
    unittest.main()
