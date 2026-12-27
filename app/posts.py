"""Автопосты в канал или группу: шесть разных рубрик в день, у каждой своё время и картинка.

Каждая рубрика выходит не больше одного раза в день, даже если бот перезапустили: за этим следит база.
"""
import asyncio
import html
import io
import logging
import re
import secrets
from datetime import datetime, timedelta

from PIL import Image, ImageDraw

from . import db as dbm
from . import llm, share
from .config import ROOT
from .deck import DECK

log = logging.getLogger("tarot.posts")

# Рубрика: (название, время по умолчанию). Порядок как в админке
KINDS = {"card": ("Карта дня", "08:30"), "zodiac1": ("Зодиак: Козерог – Близнецы", "10:00"),
         "zodiac2": ("Зодиак: Рак – Стрелец", "11:30"), "lesson": ("Значение карты", "14:30"),
         "choice": ("Выбери карту", "18:00"), "evening": ("Послание на вечер", "21:00")}
# Первая половина года и вторая
SIGNS = {"zodiac1": [("♑️", "Козерог"), ("♒️", "Водолей"), ("♓️", "Рыбы"), ("♈️", "Овен"), ("♉️", "Телец"), ("♊️", "Близнецы")],
         "zodiac2": [("♋️", "Рак"), ("♌️", "Лев"), ("♍️", "Дева"), ("♎️", "Весы"), ("♏️", "Скорпион"), ("♐️", "Стрелец")]}
CARDS = {"zodiac1": 6, "zodiac2": 6, "choice": 3}       # сколько карт в рубрике, остальным нужна одна
LINK_TEXT = "🔮 Узнай, что тебя ждёт сейчас"             # подпись ссылки в каждом посте
LATE = 60         # если бот был выключен, пост ещё можно выложить с опозданием до часа
RETRY = 10        # через сколько минут пробовать снова после сбоя
GAP = 5           # самое малое расстояние между постами, минуты
MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()

_ZODIAC = ("Напиши карту дня для знаков зодиака. Знаки и выпавшие карты:\n{list}\nДля каждого знака одно законченное "
           "предложение, строго до 95 знаков: настроение дня по этой карте и маленький совет. Название знака и карты "
           "не повторяй, все шесть начинай по-разному. Ответь строго так, шесть строк:\n[1] текст\n[2] текст\nи так до [6]")
TASK = {
    "card": "Напиши пост «Карта дня» по карте «{0}» в прямом положении. Два коротких абзаца, всего до 500 знаков: "
            "какое настроение у дня и один простой шаг, который можно сделать сегодня.",
    "lesson": "Напиши пост «Значение карты» про карту «{0}». Два-три коротких абзаца, всего до 650 знаков: "
              "что на ней обычно изображают, что она значит прямой и что меняется, когда она перевёрнута.",
    "evening": "Напиши пост «Послание на вечер» по карте «{0}». До 450 знаков: спокойный тон, помоги выдохнуть и "
               "отпустить день. Последним абзацем один вопрос, над которым приятно подумать перед сном.",
    "choice": "Игра «Выбери карту»: читатель выбирает 1, 2 или 3. Под номерами лежат карты: 1 «{0}», 2 «{1}», 3 «{2}». "
              "Для каждой напиши послание читателю на ближайшие дни, до 190 знаков. Ответь строго так:\n"
              "[1] послание\n[2] послание\n[3] послание",
    "zodiac1": _ZODIAC, "zodiac2": _ZODIAC,
}


def task(kind: str, cards: list) -> str:
    names = [DECK[c]["name"] for c in cards]
    if kind in SIGNS:
        return TASK[kind].format(list="\n".join(f"{i}. {s}: {n}" for i, ((_, s), n) in enumerate(zip(SIGNS[kind], names), 1)))
    return TASK[kind].format(*names)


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


def numbered(text: str, n: int) -> list:
    found = dict(re.findall(r"\[(\d)\]\s*(.+?)(?=\n?\s*\[\d\]|\Z)", text, flags=re.S))
    if set(found) != {str(i) for i in range(1, n + 1)}:
        raise ValueError(f"нужно частей: {n}, пришло: {len(found)}")
    return [found[str(i)] for i in range(1, n + 1)]


def caption(kind: str, cards: list, text: str, day, link: str) -> str:
    """Подпись в HTML, в конце всегда ссылка на бота. ValueError, если ответ нейросети не подходит по формату."""
    names = [DECK[c]["name"] for c in cards]
    date = f"{day.day} {MONTHS[day.month - 1]}"
    end = f'\n\n<a href="{html.escape(link)}">{LINK_TEXT}</a>'
    if kind in SIGNS:
        rows = [f"{icon} <b>{sign}: {name}</b>\n{html.escape(fit(t, 105))}"
                for (icon, sign), name, t in zip(SIGNS[kind], names, numbered(text, 6))]
        return f"✨ <b>Карта дня для знаков зодиака, часть {kind[-1]}</b>\n{date}\n\n" + "\n\n".join(rows) + end
    if kind == "choice":
        parts = [f"<b>{i}.</b> <tg-spoiler>{html.escape(n + '. ' + fit(t, 220))}</tg-spoiler>"
                 for i, (n, t) in enumerate(zip(names, numbered(text, 3)), 1)]
        return ("🃏 <b>Выбери карту: 1, 2 или 3</b>\n\nЗадержи взгляд на той, что тянет сильнее, "
                "и открой её послание.\n\n" + "\n\n".join(parts) + end)
    body = html.escape(fit(text, 800))
    if not body:
        raise ValueError("пустой текст")
    head = {"card": f"☀️ <b>Карта дня: {names[0]}</b>\n{date}", "lesson": f"📖 <b>Значение карты: {names[0]}</b>",
            "evening": f"🌙 <b>Послание на вечер: {names[0]}</b>"}[kind]
    return f"{head}\n\n{body}{end}"


def picture(kind: str, cards: list, day, bot_name: str) -> bytes:
    """Готовый фон из assets/posts, поверх него карта, дата и имя бота."""
    with Image.open(ROOT / "assets" / "posts" / f"{kind}.jpg") as src:
        img = src.convert("RGB").resize(share.SIZE)
    d = ImageDraw.Draw(img)

    def text(y, value, px, color, weight=500):
        while d.textlength(value, share.font(px, weight)) > 900:
            px -= 2
        d.text((540, y), value, font=share.font(px, weight), fill=color, anchor="mm")

    if kind == "choice":
        for x in (200, 540, 880):
            art = share.card_image({"id": "back", "reversed": False}, 300)
            img.paste(art, (x - 150, 455), art)
    elif kind not in SIGNS:
        if kind == "card":
            text(205, f"{day.day} {MONTHS[day.month - 1]}", 40, share.LILAC)
        art = share.card_image({"id": cards[0], "reversed": False}, 540)
        img.paste(art, (270, 275), art)
        text(1155, DECK[cards[0]]["name"], 60, share.PALE)
    text(1245, "@" + bot_name, 42, share.GOLD, 600)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=90)
    return out.getvalue()


class Posts:
    """send(куда, картинка, подпись) отправляет пост и возвращает его номер."""

    def __init__(self, cfg, db, send=None, bot_name=None, problem=None):
        self.cfg, self.db, self.send, self.bot_name, self.problem = cfg, db, send, bot_name, problem
        self.error, self.wait = "", {}
        self.drafts = {}      # подготовленные вручную посты: номер → содержимое
        self._upgrade()

    def _set(self, key: str, value):
        self.db.c.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", ("post." + key, str(value)))

    def _upgrade(self):
        """Прошлая версия знала только утро и вечер. Если посты были включены, включаем все шесть рубрик."""
        old = {r["key"][5:]: r["value"] for r in self.db.all("SELECT * FROM settings WHERE key LIKE 'post.%'")}
        if "morning_on" not in old:
            return
        on = int("1" in (old.get("morning_on"), old.get("evening_on")))
        with self.db.tx():
            for kind, (_, time) in KINDS.items():
                self._set(kind + "_on", on)
                self._set(kind, time)
            self.db.c.execute("DELETE FROM settings WHERE key IN ('post.morning_on','post.morning')")
            self.db.c.execute("DELETE FROM posts WHERE status='skip'")
            self.db.c.execute("UPDATE posts SET slot=kind WHERE slot IN ('morning','evening') AND kind<>''")
            self._skip_past()

    def _skip_past(self):
        """Время на сегодня уже прошло: начинаем с завтра, а не выкладываем всё разом."""
        now, conf = dbm.now(), self.config()["slots"]
        for kind, c in conf.items():
            if c["time"] <= now.strftime("%H:%M"):
                self.db.c.execute("INSERT OR IGNORE INTO posts(day,slot,kind,cards,status,created) "
                                  "VALUES(?,?,'','','skip',?)", (now.date().isoformat(), kind, now.isoformat()))

    # ---------- настройки
    def config(self) -> dict:
        s = {r["key"][5:]: r["value"] for r in self.db.all("SELECT * FROM settings WHERE key LIKE 'post.%'")}
        return {"channel": s.get("channel", ""),
                "slots": {k: {"title": title, "on": s.get(k + "_on") == "1", "time": s.get(k, time)}
                          for k, (title, time) in KINDS.items()}}

    def save(self, channel: str, slots: dict):
        """slots: {рубрика: (включена, "ЧЧ:ММ")}"""
        with self.db.tx():
            self._set("channel", channel)
            for kind, (on, time) in slots.items():
                self._set(kind + "_on", int(on))
                self._set(kind, time)
            self.db.c.execute("DELETE FROM posts WHERE day=? AND status='skip'", (dbm.now().date().isoformat(),))
            self._skip_past()
        self.error, self.wait = "", {}

    def view(self) -> dict:
        last = self.db.one("SELECT kind, created FROM posts WHERE status='sent' ORDER BY created DESC LIMIT 1")
        came = self.db.one("SELECT COUNT(*) n FROM users WHERE ref_kind='channel'")["n"]
        return {"conf": self.config(), "last": last, "error": self.error, "came": came, "today": self.today()}

    # ---------- расписание
    def today(self) -> list:
        """Что сегодня вышло и что ещё выйдет, по порядку времени."""
        c, now = self.config(), dbm.now()
        rows = {r["slot"]: r for r in self.db.all("SELECT * FROM posts WHERE day=?", now.date().isoformat())}
        out = []
        for kind, s in c["slots"].items():
            row = rows.pop(kind, None)
            if row and row["status"] != "skip":
                out.append({"title": s["title"], "time": row["created"][11:16], "state": row["status"]})
            elif s["on"] and c["channel"]:
                h, m = map(int, s["time"].split(":"))
                late = (now - now.replace(hour=h, minute=m, second=0, microsecond=0)) / timedelta(minutes=1)
                state = "skip" if row else "planned" if late < 0 else "now" if late < LATE else "missed"
                out.append({"title": s["title"], "time": s["time"], "state": state})
        for row in rows.values():                              # выложенные вручную сверх расписания
            if row["kind"] in KINDS:
                out.append({"title": KINDS[row["kind"]][0], "time": row["created"][11:16], "state": row["status"]})
        return sorted(out, key=lambda x: x["time"])

    def planned(self, kind: str):
        """Время, если рубрика сегодня ещё только должна выйти, иначе None."""
        c, now = self.config(), dbm.now()
        s = c["slots"][kind]
        if not s["on"] or self.db.one("SELECT 1 x FROM posts WHERE day=? AND slot=?", now.date().isoformat(), kind):
            return None
        limit = (now - timedelta(minutes=LATE)).strftime("%H:%M") if now.hour * 60 + now.minute >= LATE else "00:00"
        return s["time"] if s["time"] > limit else None

    def due(self) -> list:
        c, now = self.config(), dbm.now()
        if not c["channel"]:
            return []
        out = []
        for kind, s in c["slots"].items():
            h, m = map(int, s["time"].split(":"))
            late = (now - now.replace(hour=h, minute=m, second=0, microsecond=0)) / timedelta(minutes=1)
            if (s["on"] and 0 <= late < LATE and now >= self.wait.get(kind, now)
                    and not self.db.one("SELECT 1 x FROM posts WHERE day=? AND slot=?", now.date().isoformat(), kind)):
                out.append(kind)
        return out

    def pick(self, n: int) -> list:
        """Случайные карты, которых не было в постах за последние пару дней."""
        used = {c for r in self.db.all("SELECT cards FROM posts WHERE status<>'skip' ORDER BY created DESC LIMIT 12")
                for c in r["cards"].split(",")}
        fresh = [c for c in DECK if c not in used]
        return secrets.SystemRandom().sample(fresh if len(fresh) >= n else list(DECK), n)

    # ---------- создание и отправка
    async def make(self, kind: str) -> tuple:
        day, cards = dbm.now().date(), self.pick(CARDS.get(kind, 1))
        messages = [{"role": "system", "content": (ROOT / "prompt_channel.txt").read_text(encoding="utf-8")},
                    {"role": "user", "content": task(kind, cards)}]
        text = await llm.complete(self.cfg, messages, lambda u: self.db.add_usage(0, self.cfg.ai_model, u))
        name = await self.bot_name()
        try:
            words = caption(kind, cards, text, day, f"https://t.me/{name}?start=channel")
        except ValueError as e:
            raise llm.LLMError(f"ответ не подошёл: {e}") from e
        return cards, await asyncio.to_thread(picture, kind, cards, day, name), words

    async def draft(self, kind: str) -> dict:
        """Готовит пост для ручной публикации. В канал ничего не уходит."""
        cards, image, words = await self.make(kind)
        num = secrets.token_hex(6)
        self.drafts[num] = {"kind": kind, "cards": cards, "image": image, "words": words}
        while len(self.drafts) > 10:                           # храним только последние
            self.drafts.pop(next(iter(self.drafts)))
        return {"id": num, "image": image, "text": words, "replaces": self.planned(kind)}

    async def publish_draft(self, num: str) -> bool:
        """Если рубрика на сегодня ещё не вышла, ручной пост выходит вместо неё, иначе дополнительно."""
        d = self.drafts.pop(num, None)                         # второе нажатие черновика уже не найдёт
        if not d:
            return False
        now = dbm.now()
        day, slot = now.date().isoformat(), d["kind"] if self.planned(d["kind"]) else "manual-" + num
        if not self._claim(day, slot, d["kind"], d["cards"], now):
            slot = "manual-" + num                             # расписание успело раньше
            self._claim(day, slot, d["kind"], d["cards"], now)
        try:
            await self._deliver(day, slot, self.config()["channel"], d["image"], d["words"])
        except NotSent:
            self.drafts[num] = d
            raise
        return True

    def _claim(self, day, slot, kind, cards, now) -> bool:
        """Сначала занимаем место в базе, потом отправляем. Так двойного поста не будет даже при сбое."""
        return bool(self.db.c.execute("INSERT OR IGNORE INTO posts(day,slot,kind,cards,status,created) VALUES(?,?,?,?,?,?)",
                                      (day, slot, kind, ",".join(cards), "sending", now.isoformat())).rowcount)

    async def _deliver(self, day, slot, channel, image, words):
        try:
            await self.send(channel, image, words)
        except NotSent:
            self.db.c.execute("DELETE FROM posts WHERE day=? AND slot=?", (day, slot))
            raise
        self.db.c.execute("UPDATE posts SET status='sent' WHERE day=? AND slot=?", (day, slot))

    async def publish(self, kind: str) -> bool:
        now = dbm.now()
        day, channel = now.date().isoformat(), self.config()["channel"]
        cards, image, words = await self.make(kind)
        if not self._claim(day, kind, kind, cards, now):
            return False
        await self._deliver(day, kind, channel, image, words)
        return True

    async def step(self):
        """За один проход выходит не больше одного поста."""
        last = self.db.one("SELECT MAX(created) t FROM posts WHERE status IN ('sent','sending')")["t"]
        if last and dbm.now() - datetime.fromisoformat(last) < timedelta(minutes=GAP):
            return
        for kind in self.due()[:1]:
            try:
                if await self.publish(kind):
                    log.info("Пост вышел: %s", KINDS[kind][0])
                self.error = ""
            except Exception as e:  # сбой поста не должен останавливать бота
                self.error = f"«{KINDS[kind][0]}» не вышел: {e}"[:300]
                self.wait[kind] = dbm.now() + timedelta(minutes=RETRY)
                log.warning("Пост «%s» не вышел: %s", KINDS[kind][0], e)

    async def run(self):
        while True:
            try:
                await self.step()
            except Exception:
                log.exception("Сбой расписания постов")
            await asyncio.sleep(20)
