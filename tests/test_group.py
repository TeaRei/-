"""Уборка строчек «вступил» и «покинул» в группе."""
import asyncio
import os
import unittest
from types import SimpleNamespace as NS
from unittest import mock
from unittest.mock import AsyncMock

from app import config

try:
    from app import bot as tg
except ImportError:  # aiogram не установлен
    tg = None


def msg(group="Rasklad_Taro_Bot_Free", **kw):
    return NS(chat=NS(username=group, type="supergroup"),
              **{"new_chat_members": None, "left_chat_member": None, "text": None, **kw})


@unittest.skipUnless(tg, "нужен aiogram")
class Group(unittest.TestCase):
    G = "Rasklad_Taro_Bot_Free"

    def test_only_join_and_leave(self):
        self.assertTrue(tg.is_join_or_leave(msg(new_chat_members=[NS(id=1)]), self.G))
        self.assertTrue(tg.is_join_or_leave(msg(left_chat_member=NS(id=1)), self.G))
        self.assertTrue(tg.is_join_or_leave(msg("rasklad_taro_bot_free", left_chat_member=NS(id=1)), self.G))
        self.assertFalse(tg.is_join_or_leave(msg(text="вступил в группу"), self.G))

    def test_other_chats_untouched(self):
        for name in ("other_group", None):
            self.assertFalse(tg.is_join_or_leave(msg(name, new_chat_members=[NS(id=1)]), self.G))

    def test_sweep(self):
        m = NS(delete=AsyncMock())
        self.assertTrue(asyncio.run(tg.sweep(m)))
        m.delete.assert_awaited_once()

    def test_no_rights_does_not_break_bot(self):
        with self.assertLogs("tarot.bot", "WARNING") as logs:
            self.assertFalse(asyncio.run(tg.sweep(NS(delete=AsyncMock(side_effect=RuntimeError("no rights"))))))
        self.assertIn("Удаление сообщений", logs.output[0])

    def test_waits_when_telegram_asks(self):
        m = NS(delete=AsyncMock(side_effect=[tg.TelegramRetryAfter(None, "flood", 0), True]))
        self.assertTrue(asyncio.run(tg.sweep(m)))

    def test_startup_check(self):
        for me, level, words in ((NS(status="administrator", can_delete_messages=True), "INFO", "работает"),
                                 (NS(status="administrator", can_delete_messages=False), "WARNING", "не работает"),
                                 (NS(status="member"), "WARNING", "не работает")):
            bot = NS(id=5, get_chat_member=AsyncMock(return_value=me))
            with self.assertLogs("tarot.bot", level) as logs:
                asyncio.run(tg.check_group(bot, self.G))
            self.assertIn(words, logs.output[0])


class Setting(unittest.TestCase):
    def name(self, value):
        with mock.patch.dict(os.environ, {"GROUP_USERNAME": value}):
            return config._group()

    def test_name(self):
        self.assertEqual(self.name(""), "Rasklad_Taro_Bot_Free")
        for v in ("my_group", "@my_group", "https://t.me/my_group", "t.me/my_group/"):
            self.assertEqual(self.name(v), "my_group")
        with self.assertRaises(config.ConfigError):
            self.name("моя группа")


if __name__ == "__main__":
    unittest.main()
