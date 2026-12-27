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

def answer(prompt):
    n = 6 if "зодиака" in prompt else 3 if "Выбери карту" in prompt else 0
    return "\n".join(f"[{i}] Текст {i} <b>." for i in range(1, n + 1)) or "Хороший день."


class Schedule(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 28, 8, 0, tzinfo=dbm.MSK)
        self.db = dbm.DB(":memory:", 25)
        self.sent, self.fail, self.llm_fail = [], None, None

        async def send(chat, image, words):
            if self.fail:
                raise self.fail
            self.sent.append((chat, words))
            return 1

        async def name():
            return "my_bot"

        async def complete(cfg, messages, on_usage):
            on_usage({"in": 10, "out": 10, "cost": 0.1})
            if self.llm_fail:
                raise self.llm_fail
            return answer(messages[1]["content"])
        self.make = lambda: posts.Posts(NS(ai_model="m"), self.db, send, name)
        for p in (mock.patch.object(dbm, "now", lambda: self.now), mock.patch.object(llm, "complete", complete),
                  mock.patch.object(posts, "picture", lambda *a: b"jpg")):
            p.start()
            self.addCleanup(p.stop)
        self.p = self.make()
        self.save(card="09:00")

    def save(self, channel="@chan", **on):
        self.p.save(channel, {k: (k in on, on.get(k, "23:00")) for k in posts.KINDS})

    def step(self, h, m=0, p=None):
        self.now = self.now.replace(hour=h, minute=m)
        asyncio.run((p or self.p).step())
        return len(self.sent)

    def full_day(self, p=None):
        for minute in range(8 * 60, 24 * 60 - 1, 2):
            self.step(minute // 60, minute % 60, p)
        self.now = (self.now + timedelta(days=1)).replace(hour=8, minute=0)

    def test_six_different_posts_with_link(self):
        self.save(**{k: t for k, (_, t) in posts.KINDS.items()})
        self.full_day()
        self.assertEqual(len(self.sent), 6)
        self.assertEqual(len({w.split("</b>")[0] for _, w in self.sent}), 6)
        for chat, words in self.sent:
            self.assertEqual(chat, "@chan")
            self.assertTrue(words.endswith(f'<a href="https://t.me/my_bot?start=channel">{posts.LINK_TEXT}</a>'))
        self.full_day()
        self.assertEqual(len(self.sent), 12)
        cards = ",".join(r["cards"] for r in self.db.all("SELECT cards FROM posts WHERE status='sent'")).split(",")
        self.assertEqual((len(cards), len(set(cards))), (36, 36))       # за два дня карты не повторились
        for _ in range(5):
            self.full_day()
        self.assertEqual(len(self.sent), 42)

    def test_once_a_day_even_after_restart(self):
        self.assertEqual([self.step(8, 59), self.step(9), self.step(9, 6), self.step(9, 12, self.make())], [0, 1, 1, 1])
        self.now += timedelta(days=1)
        self.assertEqual(self.step(9), 2)

    def test_not_all_at_once(self):
        self.save(card="09:00", lesson="09:00", evening="09:01")
        self.assertEqual([self.step(9, m) for m in (0, 1, 4, 5, 6, 10)], [1, 1, 1, 2, 2, 3])

    def test_late_start(self):
        self.assertEqual(self.step(10, 30), 0)
        self.now += timedelta(days=1)
        self.assertEqual(self.step(9, 50), 1)

    def test_no_post_at_the_moment_of_saving(self):
        self.now = self.now.replace(hour=9, minute=30)
        self.save(card="09:00", evening="19:00")
        self.assertEqual([self.step(9, 30), self.step(19)], [0, 1])
        self.save(card="09:00", evening="20:00")               # вечерний сегодня уже был
        self.assertEqual(self.step(20), 1)

    def test_time_moved_later_same_day(self):
        self.now = self.now.replace(hour=10)
        self.save(card="09:00")
        self.save(card="11:00")
        self.assertEqual(self.step(11), 1)

    def test_off_or_no_channel(self):
        self.save("", card="09:00")
        self.assertEqual(self.step(9), 0)
        self.save()
        self.assertEqual(self.step(23), 0)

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
        self.llm_fail = llm.LLMError("сбой")
        with self.assertLogs("tarot.posts"):
            self.assertEqual(self.step(9), 0)
        self.llm_fail = None
        self.assertEqual(self.step(9, 11), 1)

    # --- вручную
    def draft(self, kind="card"):
        return asyncio.run(self.p.draft(kind))

    def publish(self, num):
        return asyncio.run(self.p.publish_draft(num))

    def test_draft_does_not_post(self):
        self.draft()
        self.assertEqual((self.sent, self.db.all("SELECT * FROM posts")), ([], []))

    def test_manual_replaces_planned(self):
        d = self.draft()
        self.assertEqual(d["replaces"], "09:00")
        self.assertTrue(self.publish(d["id"]))
        self.assertFalse(self.publish(d["id"]))                # двойное нажатие
        self.assertEqual(self.step(9), 1)
        self.assertEqual(self.sent[0], ("@chan", d["text"]))

    def test_manual_extra_after_scheduled(self):
        self.step(9)
        for _ in range(2):
            d = self.draft()
            self.assertIsNone(d["replaces"])
            self.publish(d["id"])
        self.publish(self.draft("lesson")["id"])               # рубрика выключена в расписании
        self.assertEqual(len(self.sent), 4)
        self.assertEqual([p["state"] for p in self.p.today()], ["sent"] * 4)

    def test_manual_when_schedule_was_first(self):
        d = self.draft()
        self.step(9)
        self.publish(d["id"])
        self.assertEqual(len(self.sent), 2)

    def test_manual_refused_can_be_repeated(self):
        d = self.draft()
        self.fail = posts.NotSent("нет прав")
        with self.assertRaises(posts.NotSent):
            self.publish(d["id"])
        self.fail = None
        self.assertTrue(self.publish(d["id"]))

    def test_today(self):
        self.save(card="09:00", lesson="12:00", evening="21:00")
        self.assertEqual([(p["time"], p["state"]) for p in self.p.today()], [("09:00", "planned"), ("12:00", "planned"), ("21:00", "planned")])
        self.step(9, 1)
        self.now = self.now.replace(hour=12, minute=5)
        self.assertEqual([(p["time"], p["state"]) for p in self.p.today()], [("09:01", "sent"), ("12:00", "now"), ("21:00", "planned")])
        self.now = self.now.replace(hour=14)
        self.assertEqual(self.p.today()[1]["state"], "missed")
        self.save(card="09:00", lesson="12:00", evening="21:00")
        self.assertEqual(self.p.today()[1]["state"], "skip")
        self.save("", card="09:00", evening="21:00")
        self.assertEqual([p["state"] for p in self.p.today()], ["sent"])

    def old_settings(self, on):
        self.db.c.execute("DELETE FROM settings WHERE key LIKE 'post.%'")
        for k, v in {"channel": "@old", "morning_on": on, "morning": "09:15", "evening_on": 0, "evening": "19:00"}.items():
            self.db.c.execute("INSERT INTO settings VALUES(?,?)", ("post." + k, str(v)))

    def test_upgrade_from_two_posts(self):
        self.old_settings(1)
        self.now = self.now.replace(hour=12)
        self.db.c.execute("INSERT INTO posts VALUES('2026-12-28','morning','card','cups_01_ace','sent',?)", (self.now.isoformat(),))
        for _ in range(2):                                     # второй запуск ничего не меняет
            conf = self.make().config()
            self.assertEqual(conf["channel"], "@old")
            self.assertTrue(all(s["on"] and s["time"] == posts.KINDS[k][1] for k, s in conf["slots"].items()))
        self.full_day(self.make())
        self.assertEqual(len(self.sent), 3)                    # только те, чьё время после обновления

    def test_upgrade_keeps_off(self):
        self.old_settings(0)
        self.assertFalse(any(s["on"] for s in self.make().config()["slots"].values()))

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
    link = "https://t.me/Free_Rasklad_Taro_Bot?start=channel"

    def words(self, kind, text):
        return posts.caption(kind, ["pentacles_08_eight"] * posts.CARDS.get(kind, 1), text, self.day, self.link)

    def test_limits_and_escape(self):
        long = "Очень длинное предложение про карту <дня> & судьбу. " * 80
        solid = "сло" * 900
        for body in (long, solid):
            for kind in posts.KINDS:
                n = posts.CARDS.get(kind)
                words = self.words(kind, "\n".join(f"[{i}] {body}" for i in range(1, n + 1)) if n else body)
                plain = re.sub(r"</?(b|tg-spoiler)>|<a [^>]+>|</a>", "", words)
                self.assertNotIn("<", plain)
                self.assertLessEqual(share.size(plain.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")), 1024)

    def test_zodiac_text(self):
        cards = ["cups_01_ace"] * 5 + ["major_21_world"]
        words = posts.caption("zodiac2", cards, "\n".join(f"[{i}] День {i}." for i in range(1, 7)), self.day, self.link)
        self.assertIn("<b>Стрелец: Мир</b>\nДень 6.", words)
        signs = [s for k in ("zodiac1", "zodiac2") for _, s in posts.SIGNS[k]]
        self.assertEqual(len(set(signs)), 12)
        self.assertIn("6. Стрелец: Мир", posts.task("zodiac2", cards))

    def test_wrong_format_refused(self):
        for kind, text in (("choice", "[1] а\n[2] б"), ("zodiac1", "[1] а\n[2] б\n[3] в"), ("card", " ")):
            with self.assertRaises(ValueError):
                self.words(kind, text)

    def test_paragraphs_and_markdown(self):
        self.assertEqual(posts.fit("**Раз.**\n\nДва.", 100), "Раз.\n\nДва.")

    def test_time(self):
        self.assertEqual([posts.clean_time(t) for t in ("9:05", "09.05", " 23:59 ")], ["09:05", "09:05", "23:59"])
        for bad in ("24:00", "9", "", "12:60"):
            with self.assertRaises(ValueError):
                posts.clean_time(bad)

    def test_picture(self):
        for kind in posts.KINDS:
            b = posts.picture(kind, ["cups_01_ace"] * posts.CARDS.get(kind, 1), self.day, "my_bot")
            self.assertEqual(Image.open(io.BytesIO(b)).size, (1080, 1350))


if __name__ == "__main__":
    unittest.main()
