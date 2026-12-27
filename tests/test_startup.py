"""Настройки, ошибки нейросети и запуск бота."""
import asyncio
import io
import os
import unittest
import urllib.error
from types import SimpleNamespace as NS
from unittest import mock

from app import config, llm

try:
    from app import bot as tg
except ImportError:  # aiogram не установлен
    tg = None

GOOD = {"BOT_TOKEN": "123456:" + "A" * 35, "WEBAPP_URL": "https://taro.example.ru", "AI_API_KEY": "sk-1",
        "SUPPORT_USERNAME": "me", "ADMIN_IDS": "7"}


class Settings(unittest.TestCase):
    def load(self, **over):
        with mock.patch.dict(os.environ, {**GOOD, **over}, clear=True), mock.patch.object(config, "load_dotenv"):
            return config.load()

    def bad(self, text, **over):
        with self.assertRaises(config.ConfigError) as e:
            self.load(**over)
        self.assertIn(text, str(e.exception))
        self.assertNotIn("\n", str(e.exception))

    def test_defaults(self):
        c = self.load()
        self.assertEqual((c.host, c.port), ("0.0.0.0", 8080))
        self.assertEqual((c.ai_url, c.ai_model), ("https://api.proxyapi.ru/v1", "deepseek/deepseek-v4-flash"))

    def test_spaces_and_quotes(self):
        c = self.load(HOST=' "0.0.0.0" ', PORT=" 3000\n", WEBAPP_URL="'https://taro.example.ru/' ",
                      SUPPORT_USERNAME=" @me ", ADMIN_IDS=" 7, 8 ")
        self.assertEqual((c.host, c.port, c.webapp_url), ("0.0.0.0", 3000, "https://taro.example.ru"))
        self.assertEqual((c.support, c.admin_ids), ("me", {7, 8}))

    def test_empty_means_default(self):
        self.assertEqual(self.load(HOST="", PORT=" ").port, 8080)

    def test_errors_name_the_variable(self):
        self.bad("WEBAPP_URL, AI_API_KEY", WEBAPP_URL="", AI_API_KEY=" ")
        self.bad("WEBAPP_URL", WEBAPP_URL="https//taro.example.ru")
        self.bad("WEBAPP_URL", WEBAPP_URL="http://taro.example.ru")
        self.bad("HOST", HOST="0,0,0,0")
        self.bad("HOST", HOST="https://taro.example.ru")
        self.bad("PORT", PORT="abc")
        self.bad("PORT", PORT="99999")
        self.bad("ADMIN_IDS", ADMIN_IDS="@me")
        self.bad("DEV_MODE", DEV_MODE="1")

    def test_token_not_leaked(self):
        with self.assertRaises(config.ConfigError) as e:
            self.load(BOT_TOKEN="123456:short-secret")
        self.assertNotIn("secret", str(e.exception))


class Neural(unittest.TestCase):
    reading = {"spread": "one", "question": "вопрос", "cards": [{"id": "major_00_fool", "reversed": False, "position": "Ответ"}]}

    def ask(self, code):
        cfg = NS(dev=False, ai_key="SECRET", ai_url="https://x/v1", ai_model="deepseek/m")
        def fail(*a, **k):
            raise urllib.error.HTTPError("u", code, "", {}, io.BytesIO(b'{"detail":"Model not allowed"}'))
        with mock.patch("urllib.request.urlopen", side_effect=fail) as m, \
                mock.patch("asyncio.sleep", mock.AsyncMock()), self.assertLogs("tarot.llm") as logs, \
                self.assertRaises(llm.LLMError):
            asyncio.run(llm.interpret(cfg, self.reading))
        self.assertNotIn("SECRET", "".join(logs.output))
        return m.call_count, "".join(logs.output)

    def test_settings_errors_not_repeated(self):
        for code, hint in ((401, "AI_API_KEY"), (403, "AI_MODEL"), (404, "AI_BASE_URL")):
            calls, log = self.ask(code)
            self.assertEqual(calls, 1)
            self.assertIn(hint, log)
            self.assertIn("Model not allowed", log)

    def test_temporary_error_repeated(self):
        self.assertEqual(self.ask(502)[0], 2)


@unittest.skipUnless(tg, "нужен aiogram")
class Setup(unittest.TestCase):
    cfg = NS(webapp_url="https://taro.example.ru")

    def fake(self, **state):
        b = mock.AsyncMock()
        b.get_my_description.return_value = NS(description=state.get("d", ""))
        b.get_my_short_description.return_value = NS(short_description=state.get("s", ""))
        b.get_my_commands.return_value = state.get("c", [])
        b.get_chat_menu_button.return_value = state.get("m")
        return b

    def test_changes_only_difference(self):
        first = self.fake()
        asyncio.run(tg.setup(first, self.cfg))
        saved = {"d": first.set_my_description.call_args.args[0], "s": first.set_my_short_description.call_args.args[0],
                 "c": first.set_my_commands.call_args.args[0],
                 "m": first.set_chat_menu_button.call_args.kwargs["menu_button"]}
        second = self.fake(**saved)
        asyncio.run(tg.setup(second, self.cfg))
        for name in ("set_my_description", "set_my_short_description", "set_my_commands", "set_chat_menu_button"):
            getattr(second, name).assert_not_called()

    def test_flood_does_not_stop_bot(self):
        b = self.fake()
        b.set_my_description.side_effect = tg.TelegramRetryAfter(method=None, message="Flood", retry_after=352)
        b.get_my_commands.side_effect = OSError("нет сети")
        with self.assertLogs("tarot.bot", "WARNING") as logs:
            asyncio.run(tg.setup(b, self.cfg))
        self.assertIn("352", logs.output[0])
        b.set_chat_menu_button.assert_called_once()


if __name__ == "__main__":
    unittest.main()
