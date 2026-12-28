"""«Поделиться раскладом»: подпись и картинка для сообщения."""
import hashlib
import hmac
import io
import random
import re

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .config import ROOT
from .deck import DECK, info

CAPTION_LIMIT = 1024  # лимит Telegram на подпись к картинке
SIZE = (1080, 1350)
FALLBACK = ROOT / "assets" / "share"
IMG_EXT = (".webp", ".png", ".jpg", ".jpeg")
PLUM, GOLD, PALE, LILAC = "#2a1148", "#e3b95b", "#f6e2ae", "#cbb9e6"

# Для 1, 3 и 5 карт: ширина карты и точки (центр по горизонтали, верх карты)
LAYOUT = {1: (520, [(540, 285)]),
          3: (308, [(200, 415), (540, 415), (880, 415)]),
          5: (230, [(200, 265), (540, 265), (880, 265), (370, 765), (710, 765)])}


# ---------- подпись
def size(text: str) -> int:
    """Длина так, как её считает Telegram: эмодзи занимает две единицы."""
    return len(text.encode("utf-16-le")) // 2


def shorten(text: str, limit: int) -> str:
    """Обрезает по концу предложения, а если не выходит, то по слову."""
    text = " ".join(text.split())
    if size(text) <= limit:
        return text
    cut = text[:max(limit - 1, 0)]
    while size(cut) > limit - 1:
        cut = cut[:-1]
    end = max(cut.rfind(c) for c in ".!?")
    if end >= limit // 3:
        return cut[:end + 1]
    return cut.rsplit(" ", 1)[0].rstrip(",;:. ") + "…"


def card_name(card: dict) -> str:
    return DECK[card["id"]]["name"] + (", перевёрнутая" if card["reversed"] else "")


def caption(reading: dict, summary: str, show_question: bool) -> str:
    title = info(reading["spread"])["title"].lower()
    parts = ["Мой расклад таро на 2027 год" if reading["spread"] == "year" else f"Мой расклад таро: {title}"]
    if show_question and reading["question"]:
        parts.append("Вопрос: " + shorten(reading["question"], 300))
    parts.append("\n".join(f"• {c['position']}: {card_name(c)}" for c in reading["cards"]))
    left = CAPTION_LIMIT - size("\n\n".join(parts)) - 2
    parts.append(shorten(summary, min(400, left)))
    return "\n\n".join(parts)


# ---------- ссылка на картинку
def token(secret: str, rid: int) -> str:
    """Подпись в адресе: перебором номеров чужой расклад не открыть."""
    return hmac.new(secret.encode(), f"share:{rid}".encode(), hashlib.sha256).hexdigest()[:32]


# ---------- картинка
def font(px: int, weight: int = 500):
    f = ImageFont.truetype(str(FALLBACK / "font.ttf"), px)
    try:
        f.set_variation_by_axes([weight])
    except OSError:  # обычный шрифт без настройки толщины
        pass
    return f


def art_file(cid: str):
    """Картинка карты из assets/cards. Порядок форматов такой же, как в мини-аппе."""
    found = [f for f in sorted((ROOT / "assets" / "cards").glob("*"))
             if f.stem.lower() == cid and f.suffix.lower() in IMG_EXT]
    return found[-1] if found else None


def card_image(card: dict, width: int) -> Image.Image:
    box = (width, width * 3 // 2)
    for path in (art_file(card["id"]), FALLBACK / f"{card['id']}.webp"):
        try:
            with Image.open(path) as src:
                src.draft("RGB", box)
                img = ImageOps.fit(src.convert("RGBA"), box, Image.Resampling.LANCZOS)
            break
        except (OSError, AttributeError, ValueError):  # нет файла или он битый, берём запасную
            continue
    else:
        img = Image.new("RGBA", box, PLUM)
    base = Image.new("RGBA", box, PLUM)
    base.alpha_composite(img)
    if card["reversed"]:
        base = base.rotate(180)
    radius = width // 18
    ImageDraw.Draw(base).rounded_rectangle((0, 0, box[0] - 1, box[1] - 1), radius, outline="#7a55ad", width=3)
    mask = Image.new("L", box, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, box[0] - 1, box[1] - 1), radius, fill=255)
    base.putalpha(mask)
    return base


def background(seed: int) -> Image.Image:
    # Свет сверху: круглый градиент, который к своему краю плавно сходит в ноль
    glow = Image.radial_gradient("L")
    edge = glow.getpixel((128, 255))
    glow = glow.point(lambda v: int(255 * max(0.0, 1 - v / edge) ** 1.2)).resize((2200, 2200), Image.Resampling.BICUBIC)
    glow = glow.crop((560, 1100, 1640, 2200))
    img = Image.new("RGB", SIZE, "#1a0a30")
    img.paste(Image.new("RGB", glow.size, "#4a2385"), (0, 0), glow)
    d, rnd = ImageDraw.Draw(img), random.Random(seed)
    for _ in range(130):
        x, y, r = rnd.randrange(SIZE[0]), rnd.randrange(SIZE[1]), rnd.choice((1, 1, 1, 2, 3))
        d.ellipse((x - r, y - r, x + r, y + r), fill=rnd.choice(("#8f78b5", "#cbb9e6", "#f6e2ae")))
    return img


def render(reading: dict, bot_name: str) -> bytes:
    img = background(reading["id"])
    d = ImageDraw.Draw(img)

    def text(x, y, value, px, color, width=1000, weight=500):
        f = font(px, weight)
        while d.textlength(value, f) > width and px > 16:
            px -= 1
            f = font(px, weight)
        d.text((x, y), value, font=f, fill=color, anchor="mm")

    n = len(reading["cards"])
    width, points = LAYOUT[n]
    height, column = width * 3 // 2, 900 if n == 1 else 330
    text(540, 125 if n != 3 else 190, info(reading["spread"])["title"], 84, PALE)
    for card, (x, y) in zip(reading["cards"], points):
        if n > 1:
            text(x, y - 30, card["position"], 30, LILAC, column)
        art = card_image(card, width)
        img.paste(art, (x - width // 2, y), art)
        text(x, y + height + 36, DECK[card["id"]]["name"], 52 if n == 1 else 36, PALE, column)
        if card["reversed"]:
            text(x, y + height + (88 if n == 1 else 74), "перевёрнутая", 32 if n == 1 else 27, LILAC, column)
    text(540, 1285, "@" + bot_name, 42, GOLD, weight=600)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=90)  # для таких сообщений Telegram принимает только JPEG
    return out.getvalue()


def cached(folder, reading: dict, bot_name: str):
    """Готовый файл по номеру расклада. Перерисовывается, только если картинку карты заменили."""
    path = folder / f"{reading['id']}.jpg"
    arts = [art_file(c["id"]) or FALLBACK / f"{c['id']}.webp" for c in reading["cards"]]
    if not path.exists() or any(f.exists() and f.stat().st_mtime > path.stat().st_mtime for f in arts):
        folder.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(render(reading, bot_name))
        tmp.replace(path)
    return path
