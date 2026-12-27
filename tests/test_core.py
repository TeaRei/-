"""Запуск: python -m unittest discover tests"""
import hashlib
import hmac
import json
import time
import unittest
from unittest import mock
from urllib.parse import urlencode

from app import db as dbm
from app.auth import check_init_data
from app.deck import DECK, SPREADS, draw
from app.llm import split_sections


def sign(token, **over):
    d = {"auth_date": str(int(time.time())), "user": json.dumps({"id": 7, "first_name": "Аня"}), **over}
    text = "\n".join(f"{k}={v}" for k, v in sorted(d.items()))
    key = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    return urlencode({**d, "hash": hmac.new(key, text.encode(), hashlib.sha256).hexdigest()})


class Core(unittest.TestCase):
    def setUp(self):
        self.db = dbm.DB(":memory:", 25)
        self.db.touch_user(7, "Аня", "anya")

    def make(self):
        return self.db.create_reading(7, "one", "вопрос", draw("one"))

    def test_deck(self):
        self.assertEqual(len(DECK), 78)
        for s in SPREADS:
            for _ in range(300):
                ids = [c["id"] for c in draw(s)]
                self.assertEqual(len(ids), len(set(ids)))

    def test_auth(self):
        self.assertEqual(check_init_data(sign("T"), "T")["id"], 7)
        self.assertIsNone(check_init_data(sign("T"), "OTHER"))
        self.assertIsNone(check_init_data(sign("T").replace("7", "8"), "T"))
        self.assertIsNone(check_init_data(sign("T", auth_date="1000"), "T"))
        self.assertIsNone(check_init_data("", "T"))

    def test_one_free_per_day_resets(self):
        self.assertEqual(self.make()["source"], "free")
        with self.assertRaises(dbm.NeedPayment):
            self.make()
        tomorrow = dbm.now() + dbm.timedelta(days=1)
        with mock.patch.object(dbm, "now", lambda: tomorrow):
            self.assertEqual(self.make()["source"], "free")

    def test_payment_counts_once(self):
        self.make()
        self.assertTrue(self.db.add_payment("c1", 7, 25))
        self.assertFalse(self.db.add_payment("c1", 7, 25))
        self.assertEqual(self.make()["source"], "credit")
        with self.assertRaises(dbm.NeedPayment):
            self.make()
        self.assertEqual(self.db.stats()["stars"], 25)

    def test_refund_once(self):
        self.db.add_payment("c1", 7, 25)
        self.db.mark_refunded("c1")
        self.db.mark_refunded("c1")
        self.assertEqual(self.db.user(7)["credits"], 0)
        self.assertEqual(self.db.stats()["stars"], 0)

    def test_foreign_reading_hidden(self):
        self.assertIsNone(self.db.reading(self.make()["id"], 8))

    def test_sections(self):
        self.assertEqual(split_sections("[1] а\nб\n[2] в\n[ИТОГ] г", 2), {"cards": ["а\nб", "в"], "summary": "г"})
        self.assertEqual(split_sections("просто текст", 1), {"cards": [""], "summary": "просто текст"})


if __name__ == "__main__":
    unittest.main()
