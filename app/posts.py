"""Автопосты в канал: утром карта дня, вечером по очереди «Выбери карту» и «Значение карты».

Каждый пост выходит не больше одного раза в день, даже если бот перезапустили: за этим следит база.
"""
import asyncio
import html
import io
import logging
import re
import secrets
from datetime import timedelta

from PIL import Image, ImageDraw

from . import db as dbm
from . import llm, share
from .config import ROOT
from .deck import DECK

log = logging.getLogger("tarot.posts")

SLOTS = ("morning", "evening")
DEFAULTS = {"channel": "", "morning_on": "0", "morning": "09:00", "evening_on": "0", "evening": "19:00"}
LATE = 180        # если бот был выключен, пост ещё можно выложить с опозданием до 3 часов
RETRY = 10        # через сколько минут пробовать снова после сбоя
MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()

TASK = {
    "card": "Напиши пост «Карта дня» по карте «{0}» в прямом положении. Два коротких абзаца, всего до 500 знаков: "
            "какое настроение у дня и один простой шаг, который можно сделать сегодня.",
    "lesson": "Напиши пост «Значение карты» про карту «{0}». Два-три коротких абзаца, всего до 650 знаков: "
              "что на ней обычно изображают, что она значит прямой и что меняется, когда она перевёрнута.",
    "choice": "Игра «Выбери карту»: читатель выбирает 1, 2 или 3. Под номерами лежат карты: 1 «{0}», 2 «{1}», 3 «{2}». "
              "Для каждой напиши послание читателю на ближайшие дни, до 200 знаков. Ответь строго так:\n"
              "[1] послание\n[2] послание\n[3] послание",
}


class NotSent(Exception):
    """Telegram точно не принял пост, его можно отправить ещё раз."""


def clean_time(raw: str) -> str:
    m = re.fullmatch(r"\s*([01]?\d|2[0-3])[:.]([0-5]\d)\s*", raw)
    if not m:
        raise ValueError(raw)
    return f"{int(m[1]):02d}:{m[2]}"


def fit(text: str, limit: int) -> str:
    """Чистит разметку и укорачивает, сохраняя абзацы."""
    out, left = [], limit
    for par in re.split(r"\n\s*\n|\n", re.sub(r"[*_#`]+", "", text)):
        par = " ".join(par.split())
        if not par:
            continue
        short = share.shorten(par, left)
        out.append(short)
        left -= share.size(short) + 2
        if short != par or left < 60:
            break
    return "\n\n".join(out)


def caption(kind: str, cards: list, text: str, day) -> str:
    """Подпись в HTML. ValueError, если ответ нейросети не подходит по формату."""
    names = [DECK[c]["name"] for c in cards]
    end = "\n\nЗадай картам свой вопрос 👇"
    if kind == "choice":
        found = dict(re.findall(r"\[([123])\]\s*(.+?)(?=\n?\s*\[[123]\]|\Z)", text, flags=re.S))
        if set(found) != {"1", "2", "3"}:
            raise ValueError("нет трёх посланий")
        parts = [f"<b>{i}.</b> <tg-spoiler>{html.escape(n + '. ' + fit(found[str(i)], 230))}</tg-spoiler>"
                 for i, n in enumerate(names, 1)]
        return ("🃏 <b>Выбери карту: 1, 2 или 3</b>\n\nЗадержи взгляд на той, что тянет сильнее, "
                "и открой её послание 🔮\n\n" + "\n\n".join(parts) + end)
    body = html.escape(fit(text, 800))
    if not body:
        raise ValueError("пустой текст")
    if kind == "card":
        return f"🌙 <b>Карта дня: {names[0]}</b>\n{day.day} {MONTHS[day.month - 1]}\n\n{body}{end}"
    return f"📖 <b>Значение карты: {names[0]}</b>\n\n{body}{end}"


def picture(kind: str, cards: list, day, bot_name: str) -> bytes:
    img = share.background(day.toordinal())
    d = ImageDraw.Draw(img)

    def text(x, y, value, px, color, weight=500):
        while d.textlength(value, share.font(px, weight)) > 980:
            px -= 2
        d.text((x, y), value, font=share.font(px, weight), fill=color, anchor="mm")

    if kind == "choice":
        text(540, 230, "Выбери карту", 96, share.PALE)
        text(540, 330, "Какая тянет сильнее?", 42, share.LILAC)
        for i, x in enumerate((200, 540, 880), 1):
            art = share.card_image({"id": "back", "reversed": False}, 308)
            img.paste(art, (x - 154, 470), art)
            text(x, 1030, str(i), 110, share.GOLD, 600)
    else:
        text(540, 125, "Карта дня" if kind == "card" else "Значение карты", 84, share.PALE)
        if kind == "card":
            text(540, 210, f"{day.day} {MONTHS[day.month - 1]}", 40, share.LILAC)
        art = share.card_image({"id": cards[0], "reversed": False}, 560)
        img.paste(art, (260, 270), art)
        text(540, 1172, DECK[cards[0]]["name"], 60, share.PALE)
    text(540, 1285, "@" + bot_name, 42, share.GOLD, 600)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=90)
    return out.getvalue()


class Posts:
    """send(куда, картинка, подпись) отправляет пост и возвращает его номер."""

    def __init__(self, cfg, db, send=None, bot_name=None, problem=None):
        self.cfg, self.db, self.send, self.bot_name, self.problem = cfg, db, send, bot_name, problem
        self.error, self.wait = "", {}

    # ---------- настройки
    def config(self) -> dict:
        s = {r["key"][5:]: r["value"] for r in self.db.all("SELECT * FROM settings WHERE key LIKE 'post.%'")}
        c = {**DEFAULTS, **s}
        return {**c, "morning_on": c["morning_on"] == "1", "evening_on": c["evening_on"] == "1"}

    def save(self, channel: str, morning_on: bool, morning: str, evening_on: bool, evening: str):
        values = {"channel": channel, "morning_on": int(morning_on), "morning": morning,
                  "evening_on": int(evening_on), "evening": evening}
        now = dbm.now()
        today = now.date().isoformat()
        with self.db.tx():
            for k, v in values.items():
                self.db.c.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", ("post." + k, str(v)))
            # Если время на сегодня уже прошло, начинаем с завтра, а не выкладываем пост в момент сохранения
            self.db.c.execute("DELETE FROM posts WHERE day=? AND status='skip'", (today,))
            for slot in SLOTS:
                if values[slot] <= now.strftime("%H:%M"):
                    self.db.c.execute("INSERT OR IGNORE INTO posts(day,slot,kind,cards,status,created) "
                                      "VALUES(?,?,'','','skip',?)", (today, slot, now.isoformat()))
        self.error, self.wait = "", {}

    def view(self) -> dict:
        last = self.db.one("SELECT kind, created FROM posts WHERE status='sent' ORDER BY created DESC LIMIT 1")
        came = self.db.one("SELECT COUNT(*) n FROM users WHERE ref_kind='channel'")["n"]
        return {"conf": self.config(), "last": last, "error": self.error, "came": came}

    # ---------- расписание
    def kind(self, slot: str, day) -> str:
        return "card" if slot == "morning" else ("choice", "lesson")[day.toordinal() % 2]

    def due(self) -> list:
        c, now = self.config(), dbm.now()
        if not c["channel"]:
            return []
        out = []
        for slot in SLOTS:
            h, m = map(int, c[slot].split(":"))
            late = (now - now.replace(hour=h, minute=m, second=0, microsecond=0)) / timedelta(minutes=1)
            if (c[slot + "_on"] and 0 <= late < LATE and now >= self.wait.get(slot, now)
                    and not self.db.one("SELECT 1 x FROM posts WHERE day=? AND slot=?", now.date().isoformat(), slot)):
                out.append(slot)
        return out

    def pick(self, n: int) -> list:
        """Случайные карты, которых не было в последних постах."""
        used = {c for r in self.db.all("SELECT cards FROM posts WHERE status<>'skip' ORDER BY created DESC LIMIT 25")
                for c in r["cards"].split(",")}
        return secrets.SystemRandom().sample([c for c in DECK if c not in used] or list(DECK), n)

    # ---------- создание и отправка
    async def make(self, kind: str) -> tuple:
        day, cards = dbm.now().date(), self.pick(3 if kind == "choice" else 1)
        messages = [{"role": "system", "content": (ROOT / "prompt_channel.txt").read_text(encoding="utf-8")},
                    {"role": "user", "content": TASK[kind].format(*(DECK[c]["name"] for c in cards))}]
        text = await llm.complete(self.cfg, messages, lambda u: self.db.add_usage(0, self.cfg.ai_model, u))
        try:
            words = caption(kind, cards, text, day)
        except ValueError as e:
            raise llm.LLMError(f"ответ не подошёл: {e}") from e
        return cards, await asyncio.to_thread(picture, kind, cards, day, await self.bot_name()), words

    async def publish(self, slot: str) -> bool:
        now = dbm.now()
        day, kind, channel = now.date().isoformat(), self.kind(slot, now.date()), self.config()["channel"]
        cards, image, words = await self.make(kind)
        # Сначала занимаем место в базе, потом отправляем. Так двойного поста не будет даже при сбое
        if not self.db.c.execute("INSERT OR IGNORE INTO posts(day,slot,kind,cards,status,created) VALUES(?,?,?,?,?,?)",
                                 (day, slot, kind, ",".join(cards), "sending", now.isoformat())).rowcount:
            return False
        try:
            await self.send(channel, image, words)
        except NotSent:
            self.db.c.execute("DELETE FROM posts WHERE day=? AND slot=?", (day, slot))
            raise
        self.db.c.execute("UPDATE posts SET status='sent' WHERE day=? AND slot=?", (day, slot))
        return True

    async def step(self):
        for slot in self.due():
            try:
                if await self.publish(slot):
                    log.info("Пост в канал вышел: %s", slot)
                self.error = ""
            except Exception as e:  # сбой поста не должен останавливать бота
                self.error = f"Последний пост не вышел: {e}"[:300]
                self.wait[slot] = dbm.now() + timedelta(minutes=RETRY)
                log.warning("Пост %s не вышел, попробую через %s мин.: %s", slot, RETRY, e)

    async def run(self):
        while True:
            try:
                await self.step()
            except Exception:
                log.exception("Сбой расписания постов")
            await asyncio.sleep(20)
