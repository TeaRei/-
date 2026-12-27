"""Задания: начисления, лимиты, защита от повторов."""
import unittest
from datetime import datetime, timedelta
from unittest import mock

from app import db as dbm
from app.deck import draw
from app.tasks import DEFAULTS, clean_channel

START = datetime(2026, 12, 1, 12, tzinfo=dbm.MSK)


class Tasks(unittest.TestCase):
    def setUp(self):
        self.now = START
        p = mock.patch.object(dbm, "now", lambda: self.now)
        p.start()
        self.addCleanup(p.stop)
        self.db = dbm.DB(":memory:", 25)
        self.db.register(1, "Хозяин")

    def credits(self, uid=1):
        return self.db.user(uid)["credits"]

    def read(self, uid):
        self.db.create_reading(uid, "one", "вопрос", draw("one"))

    def conf(self, channel="", **over):
        self.db.tasks.save({t: {**d, **over.get(t, {})} for t, d in DEFAULTS.items()}, channel)

    def task(self, name, uid=1):
        return next((t for t in self.db.tasks.list(uid) if t["id"] == name), None)

    # --- пригласи друга
    def test_invite_after_first_reading_once(self):
        self.db.register(2, "Друг", "", 1, "ref")
        self.assertEqual(self.credits(), 0)          # просто зашёл
        self.read(2)
        self.assertEqual(self.credits(), 1)
        self.now += timedelta(days=1)
        self.read(2)
        self.db.register(2, "Друг", "", 1, "ref")
        self.assertEqual(self.credits(), 1)

    def test_invite_not_self_not_old(self):
        self.db.register(1, "Хозяин", "", 1, "ref")
        self.read(1)
        self.db.register(3, "Старый")
        self.db.register(3, "Старый", "", 1, "ref")
        self.read(3)
        self.assertEqual(self.credits(), 0)

    def test_invite_month_limit(self):
        for uid in range(10, 25):
            self.db.register(uid, "Друг", "", 1, "ref")
            self.read(uid)
        self.assertEqual(self.credits(), 10)
        self.assertTrue(self.task("invite")["done"])
        self.assertEqual(self.db.tasks.stats()["invite"], {"done": 15, "given": 10})
        self.now = datetime(2027, 1, 1, 0, 5, tzinfo=dbm.MSK)
        self.read(24)                                 # тот же друг в новом месяце второй раз не считается
        self.assertEqual(self.credits(), 10)
        self.db.register(30, "Друг", "", 1, "ref")
        self.read(30)
        self.assertEqual(self.credits(), 11)

    # --- поделись раскладом
    def test_share_on_entry_with_limit(self):
        for uid in range(10, 15):
            self.db.register(uid, "Гость", "", 1, "share")
            self.db.register(uid, "Гость", "", 1, "share")
        self.assertEqual(self.credits(), 3)

    def test_one_friend_one_reward(self):
        self.db.register(2, "Гость", "", 1, "share")
        self.read(2)
        self.db.register(2, "Гость", "", 1, "ref")
        self.assertEqual(self.credits(), 1)
        self.assertEqual(self.db.tasks.stats()["invite"]["done"], 0)

    # --- серия дней
    def visit_days(self, n):
        for _ in range(n):
            self.db.tasks.visit(1)
            self.db.tasks.visit(1)                    # второй раз за день не считается
            self.now += timedelta(days=1)

    def test_streak(self):
        self.visit_days(6)
        self.assertEqual(self.credits(), 0)
        self.assertEqual(self.task("streak")["progress"], 6)
        self.visit_days(1)
        self.assertEqual(self.credits(), 1)
        self.visit_days(7)
        self.assertEqual(self.credits(), 2)

    def test_streak_broken(self):
        self.visit_days(6)
        self.now += timedelta(days=1)
        self.assertEqual(self.task("streak")["progress"], 0)
        self.visit_days(1)
        self.assertEqual((self.credits(), self.task("streak")["progress"]), (0, 1))

    # --- подписка
    def test_subscribe_once_and_hidden_without_channel(self):
        self.assertIsNone(self.task("subscribe"))
        self.assertEqual(self.db.tasks.subscribed(1), 0)
        self.conf("@chan", subscribe={"reward": 2})
        self.assertEqual([self.db.tasks.subscribed(1) for _ in range(3)], [2, 0, 0])
        self.conf("@other")
        self.db.tasks.subscribed(1)
        self.assertEqual(self.credits(), 2)

    def test_channel_names(self):
        for raw in ("@my_chan", "my_chan", "https://t.me/my_chan", " t.me/my_chan/ "):
            self.assertEqual(clean_channel(raw), "@my_chan")
        self.assertEqual(clean_channel(" "), "")
        for raw in ("канал", "@a b", "https://t.me/+AbCdEf"):
            with self.assertRaises(ValueError):
                clean_channel(raw)

    # --- настройки и целостность
    def test_disabled_gives_nothing(self):
        self.conf(invite={"on": 0}, share={"on": 0}, streak={"on": 0})
        self.db.register(2, "Друг", "", 1, "ref")
        self.read(2)
        self.db.register(3, "Гость", "", 1, "share")
        self.visit_days(8)
        self.assertEqual(self.credits(), 0)
        self.assertEqual(self.db.tasks.list(1), [])

    def test_news_shown_once(self):
        self.db.register(2, "Гость", "", 1, "share")
        self.assertEqual(self.db.tasks.take_news(1), [{"task": "share", "amount": 1, "count": 1}])
        self.assertEqual(self.db.tasks.take_news(1), [])

    def test_all_or_nothing(self):
        """Сбой посреди начисления отменяет и расклад друга, и запись о награде."""
        self.db.register(2, "Друг", "", 1, "ref")
        with mock.patch.object(self.db.tasks, "friend_read", side_effect=lambda uid: (self.db.tasks._award("invite", 1, "2"), 1 / 0)):
            with self.assertRaises(ZeroDivisionError):
                self.read(2)
        self.assertEqual((self.credits(), self.db.tasks.stats()["invite"]["done"], self.db.history(2)), (0, 0, []))
        self.read(2)
        self.assertEqual(self.credits(), 1)


if __name__ == "__main__":
    unittest.main()
