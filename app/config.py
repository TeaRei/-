"""Настройки из переменных окружения или файла .env."""
import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
AI_URL = "https://api.proxyapi.ru/v1"
AI_MODEL = "deepseek/deepseek-v4-flash"
GROUP = "Rasklad_Taro_Bot_Free"  # здесь бот убирает «вступил в группу» и «покинул группу»


class ConfigError(Exception):
    """Настройка не заполнена или заполнена неверно. Текст показывается в логе одной строкой."""


@dataclass(frozen=True)
class Config:
    bot_token: str
    webapp_url: str
    admin_ids: frozenset
    support: str
    ai_key: str
    ai_url: str
    ai_model: str
    default_price: int
    host: str
    port: int
    db_path: Path
    dev: bool
    group: str = ""


def env(name: str, default: str = "") -> str:
    """Значение без пробелов и кавычек по краям. Пустая переменная равна незаданной."""
    return os.environ.get(name, "").strip(" \t\r\n\"'«»“”\u00a0\u200b\ufeff") or default


def _int(name: str, default: str, low: int, high: int) -> int:
    raw = env(name, default)
    if not re.fullmatch(r"[0-9]+", raw) or not low <= int(raw) <= high:
        raise ConfigError(f"{name}: нужно целое число от {low} до {high}, например {default}. Сейчас: «{raw}».")
    return int(raw)


def _url(name: str, default: str = "") -> str:
    raw = env(name, default).rstrip("/")
    if raw and not re.fullmatch(r"https?://[^\s/:]+(:\d+)?(/\S*)?", raw):
        raise ConfigError(f"{name}: адрес должен начинаться с https:// (с двоеточием) и быть без пробелов. "
                          f"Сейчас: «{raw}».")
    return raw


def _admins() -> frozenset:
    ids = [x for x in re.split(r"[\s,;]+", env("ADMIN_IDS")) if x]
    for x in ids:
        if not re.fullmatch(r"[0-9]+", x):
            raise ConfigError(f"ADMIN_IDS: нужны числовые Telegram ID через запятую, а не ник. "
                              f"Свой ID покажет @userinfobot. Сейчас: «{x}».")
    return frozenset(map(int, ids))


def _host() -> str:
    host = env("HOST", "0.0.0.0")
    if not re.fullmatch(r"[0-9]{1,3}(\.[0-9]{1,3}){3}|localhost|[0-9a-fA-F:]*:[0-9a-fA-F:]*", host):
        raise ConfigError(f"HOST: впиши 0.0.0.0 (адрес сайта сюда не нужен) или удали переменную. Сейчас: «{host}».")
    return host


def _group() -> str:
    raw = re.sub(r"^(https?://)?t\.me/|^@", "", env("GROUP_USERNAME", GROUP)).rstrip("/")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", raw):
        raise ConfigError(f"GROUP_USERNAME: нужно имя группы, например {GROUP}. Сейчас: «{raw}».")
    return raw


def load() -> Config:
    load_dotenv(ROOT / ".env")
    dev = env("DEV_MODE", "0") == "1"
    if dev and env("BOT_TOKEN"):
        raise ConfigError("DEV_MODE=1 нельзя включать вместе с BOT_TOKEN: в этом режиме нет проверки входа. "
                          "Удали DEV_MODE.")
    if not dev:
        missing = [n for n in ("BOT_TOKEN", "WEBAPP_URL", "AI_API_KEY", "SUPPORT_USERNAME") if not env(n)]
        if missing:
            raise ConfigError("Не заполнено: " + ", ".join(missing) + ". Добавь эти переменные в настройках "
                              "хостинга (или в файле .env) и перезапусти бота.")
        # Сам токен в лог не выводим
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{30,}", env("BOT_TOKEN")):
            raise ConfigError("BOT_TOKEN: не похоже на токен. Скопируй его целиком из @BotFather, вид 123456:ABC...")
        if not env("AI_API_KEY").isascii() or re.search(r"\s", env("AI_API_KEY")):
            raise ConfigError("AI_API_KEY: внутри ключа пробел или русские буквы. Скопируй ключ из ProxyAPI заново.")
    webapp = _url("WEBAPP_URL")
    if not dev and not webapp.startswith("https://"):
        raise ConfigError(f"WEBAPP_URL: нужен https://, иначе Telegram не откроет мини-апп. Сейчас: «{webapp}».")
    return Config(
        bot_token=env("BOT_TOKEN"),
        webapp_url=webapp,
        admin_ids=_admins(),
        support=env("SUPPORT_USERNAME").lstrip("@"),
        ai_key=env("AI_API_KEY"),
        ai_url=_url("AI_BASE_URL", AI_URL),
        ai_model=env("AI_MODEL", AI_MODEL),
        default_price=_int("DEFAULT_PRICE_STARS", "25", 1, 10000),
        host=_host(),
        port=_int("PORT", "8080", 1, 65535),
        db_path=ROOT / env("DB_PATH", "data/tarot.db"),
        dev=dev,
        group=_group(),
    )
