"""Настройки из .env."""
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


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


def load() -> Config:
    e = os.environ.get
    cfg = Config(
        bot_token=e("BOT_TOKEN", "").strip(),
        webapp_url=e("WEBAPP_URL", "").strip().rstrip("/"),
        admin_ids=frozenset(int(x) for x in e("ADMIN_IDS", "").replace(" ", "").split(",") if x),
        support=e("SUPPORT_USERNAME", "").strip().lstrip("@"),
        ai_key=e("AI_API_KEY", "").strip(),
        ai_url=e("AI_BASE_URL", "https://api.proxyapi.ru/openai/v1").strip().rstrip("/"),
        ai_model=e("AI_MODEL", "gpt-4o-mini").strip(),
        default_price=int(e("DEFAULT_PRICE_STARS", "25")),
        host=e("HOST", "127.0.0.1"),
        port=int(e("PORT", "8080")),
        db_path=ROOT / e("DB_PATH", "data/tarot.db"),
        dev=e("DEV_MODE", "0").strip() == "1",
    )
    if cfg.dev and cfg.bot_token:
        raise SystemExit("DEV_MODE=1 нельзя включать вместе с BOT_TOKEN: в этом режиме нет проверки входа.")
    if not cfg.dev:
        missing = [n for n, v in (("BOT_TOKEN", cfg.bot_token), ("WEBAPP_URL", cfg.webapp_url),
                                  ("AI_API_KEY", cfg.ai_key), ("SUPPORT_USERNAME", cfg.support)) if not v]
        if missing:
            raise SystemExit("В .env не заполнено: " + ", ".join(missing))
        if not cfg.webapp_url.startswith("https://"):
            raise SystemExit("WEBAPP_URL должен начинаться с https://, иначе Telegram не откроет мини-апп.")
    return cfg
