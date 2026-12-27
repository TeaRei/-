"""Толкование через ProxyAPI (OpenAI-совместимый API)."""
import asyncio
import json
import logging
import re
import urllib.error
import urllib.request

from .config import ROOT
from .deck import DECK, SPREADS

log = logging.getLogger("tarot.llm")


# Повтор тут не поможет, нужно менять настройки
FATAL = {
    401: "неверный ключ, проверь AI_API_KEY",
    402: "на балансе ProxyAPI не хватает денег",
    403: "модель или адрес не разрешены этому ключу. Разреши модель из AI_MODEL в настройках ключа "
         "в кабинете ProxyAPI или впиши другую",
    404: "неверный адрес или имя модели, проверь AI_BASE_URL и AI_MODEL",
}


class LLMError(Exception):
    fatal = False


def build_messages(reading: dict) -> list:
    cards = "\n".join(
        f"[{i}] {c['position']}: {DECK[c['id']]['name']}, {'перевёрнутая' if c['reversed'] else 'прямая'}"
        for i, c in enumerate(reading["cards"], 1))
    question = reading["question"] or "вопроса нет, это карта дня"
    return [
        {"role": "system", "content": (ROOT / "prompt.txt").read_text(encoding="utf-8")},
        {"role": "user", "content": f"Расклад: {SPREADS[reading['spread']]['title']}\n"
                                    f"Вопрос: {question}\nКарты:\n{cards}"},
    ]


def parse_usage(answer: dict):
    """Токены и стоимость из ответа. ProxyAPI сам присылает точную сумму списания в cost_rub."""
    u = answer.get("usage")
    if not isinstance(u, dict):
        return None
    cost = u.get("cost_rub")
    return {"in": int(u.get("prompt_tokens") or 0), "out": int(u.get("completion_tokens") or 0),
            "cost": float(cost) if isinstance(cost, (int, float)) else None}


def _post(url: str, key: str, body: dict) -> tuple:
    """Возвращает (текст, расход токенов)."""
    req = urllib.request.Request(
        url + "/chat/completions", data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            answer = json.load(r)
            text, usage = answer["choices"][0]["message"]["content"], parse_usage(answer)
    except urllib.error.HTTPError as e:
        answer = e.read()[:500].decode("utf-8", "replace")
        reason = FATAL.get(e.code)
        err = LLMError(f"HTTP {e.code}, {reason or 'временный сбой или неверный запрос'}. Ответ: {answer}")
        err.fatal = reason is not None
        raise err from e
    except (OSError, ValueError, KeyError, IndexError, TypeError) as e:
        raise LLMError(repr(e)) from e
    return (text or "").strip(), usage


def get_balance(cfg):
    """Остаток на балансе ProxyAPI или None, если бот подключён к другому сервису."""
    host = "https://api.proxyapi.ru"
    if cfg.ai_url != host and not cfg.ai_url.startswith(host + "/"):
        return None
    req = urllib.request.Request(host + "/proxyapi/balance", headers={"Authorization": f"Bearer {cfg.ai_key}"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return float(json.load(r)["balance"])
    except urllib.error.HTTPError as e:
        answer = e.read()[:300].decode("utf-8", "replace")
        raise LLMError(f"HTTP {e.code}: {answer}") from e
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise LLMError(repr(e)) from e


async def interpret(cfg, reading: dict, on_usage=lambda usage: None) -> str:
    if cfg.dev and not cfg.ai_key:
        await asyncio.sleep(1.5)
        lines = [f"[{i}] {DECK[c['id']]['name']}. Здесь будет толкование от нейросети."
                 for i, c in enumerate(reading["cards"], 1)]
        return "\n".join(lines) + "\n[ИТОГ] Это режим просмотра. Впиши AI_API_KEY в .env, и появится настоящий текст."
    return await complete(cfg, build_messages(reading), on_usage)


async def complete(cfg, messages: list, on_usage=lambda usage: None) -> str:
    """Запрос к нейросети с одним повтором при временном сбое."""
    body = {"model": cfg.ai_model, "messages": messages}
    if cfg.ai_model.startswith("deepseek/"):
        body["reasoning_effort"] = "none"  # без скрытых рассуждений: быстрее и дешевле
    for attempt in (1, 2):
        try:
            text, usage = await asyncio.to_thread(_post, cfg.ai_url, cfg.ai_key, body)
            if usage:
                on_usage(usage)  # за пустой ответ деньги тоже списываются
            if not text:
                raise LLMError("пустой ответ")
            return text
        except LLMError as e:
            if e.fatal:
                log.error("Нейросеть не ответила: %s", e)
                raise
            log.warning("Нейросеть не ответила (попытка %s): %s", attempt, e)
            if attempt == 2:
                raise
            await asyncio.sleep(1)


def split_sections(text: str, n: int) -> dict:
    """Делит ответ на тексты по картам и итог. Если формат нарушен, всё уходит в итог."""
    parts = re.split(r"^\s*\[(\d+|ИТОГ)\]\s*", text, flags=re.M)
    found = {parts[i]: parts[i + 1].strip() for i in range(1, len(parts) - 1, 2)}
    if "ИТОГ" not in found:
        return {"cards": [""] * n, "summary": re.sub(r"\[(\d+|ИТОГ)\]\s*", "", text).strip()}
    return {"cards": [found.get(str(i), "") for i in range(1, n + 1)], "summary": found["ИТОГ"]}
