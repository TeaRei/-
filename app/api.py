"""HTTP API мини-аппа и раздача статики."""
import asyncio
import base64
import hmac
import json
import logging

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import llm, share
from .auth import check_init_data
from .config import ROOT
from .db import NeedPayment
from .deck import DECK, SPREADS, YEAR, draw
from .posts import KINDS, NotSent, clean_time
from .tasks import clean_channel

log = logging.getLogger("tarot.api")
IMG_EXT = share.IMG_EXT
VIDEO_EXT = (".mp4", ".webm")


class NewReading(BaseModel):
    spread: str
    question: str = Field("", max_length=500)


class Price(BaseModel):
    price: int = Field(ge=1, le=10000)


class YearConf(BaseModel):
    price: int = Field(ge=1, le=10000)
    on: bool


class TokenPrices(BaseModel):
    input: float = Field(ge=0, le=100000)
    output: float = Field(ge=0, le=100000)


class Share(BaseModel):
    show_question: bool = False


class TaskConf(BaseModel):
    on: bool
    reward: int = Field(ge=1, le=50)
    limit: int = Field(ge=1, le=1000)


class TasksConf(BaseModel):
    invite: TaskConf
    subscribe: TaskConf
    streak: TaskConf
    share: TaskConf
    channel: str = Field("", max_length=100)


class PostSlot(BaseModel):
    on: bool
    time: str = Field(max_length=10)


class PostsConf(BaseModel):
    channel: str = Field("", max_length=100)
    slots: dict[str, PostSlot]


class PostDraft(BaseModel):
    kind: str


class PostSend(BaseModel):
    id: str = Field(max_length=40)
    to_me: bool = False


class Grant(BaseModel):
    user_id: int
    amount: int = Field(ge=1, le=1000)


def fail(status: int, code: str, message: str):
    return HTTPException(status, {"code": code, "message": message})


def find_assets(folder: str, exts: tuple) -> dict:
    """{имя без расширения: ссылка}. Метка времени в ссылке сбрасывает кэш после замены файла."""
    out = {}
    for f in sorted((ROOT / "assets" / folder).glob("*")):
        if f.suffix.lower() in exts:
            out[f.stem.lower()] = f"/assets/{folder}/{f.name}?v={int(f.stat().st_mtime)}"
    return out


def create_app(cfg, db, make_invoice=None, send_share=None, bot_name=None,
               is_member=None, channel_problem=None, posts=None) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    locks: dict = {}
    share_dir = cfg.db_path.parent / "share"
    secret = cfg.bot_token or "dev"

    async def ref_link(uid: int, kind: str = "share"):
        """Личная ссылка на бота. None, если Telegram сейчас не отвечает: приложение откроется и без неё."""
        try:
            return f"https://t.me/{await bot_name()}?start={kind}_{uid}" if bot_name else None
        except Exception as e:
            log.warning("Не узнал имя бота: %s", e)
            return None

    def current_user(request: Request) -> dict:
        if cfg.dev:
            return {**db.touch_user(1, "Разработчик", "dev"), "admin": True}
        tg = check_init_data(request.headers.get("X-Init-Data", ""), cfg.bot_token)
        if not tg:
            raise fail(401, "auth", "Открой приложение заново из бота.")
        name = " ".join(x for x in (tg.get("first_name"), tg.get("last_name")) if x)
        user = db.touch_user(tg["id"], name, tg.get("username") or "")
        return {**user, "admin": tg["id"] in cfg.admin_ids}

    def admin(user: dict = Depends(current_user)) -> dict:
        if not user["admin"]:
            raise fail(403, "forbidden", "Этот раздел только для админов.")
        return user

    def me_view(uid: int, is_admin: bool) -> dict:
        u = db.user(uid)
        return {"free": db.free_left(u), "credits": u["credits"], "price": db.price, "admin": is_admin,
                "year": {**db.year_conf(), "opened": bool(db.year(uid)), "paid": db.year_paid(uid)}}

    def year_view(r: dict) -> dict:
        """Закрытые месяцы уходят в приложение без карт: подсмотреть их до оплаты нельзя."""
        paid, rest = db.year_paid(r["user_id"]), db.year(r["user_id"])["text"]
        first = llm.split_sections(r["text"], 1) if r["text"] else None
        months = llm.split_sections(rest, len(r["cards"]) - 1) if paid and rest else None
        return {"id": r["id"], "spread": r["spread"], "question": "", "created": r["created"], "paid": paid,
                "cards": [c if paid or not i else {"position": c["position"], "locked": True}
                          for i, c in enumerate(r["cards"])],
                "first": first and {"text": first["cards"][0], "step": first["summary"]}, "months": months}

    def shared(r: dict) -> dict:
        """Из расклада на год показываем друзьям только январь."""
        return {**r, "cards": r["cards"][:1]} if r["spread"] == "year" else r

    def view(r: dict) -> dict:
        if r["spread"] == "year":
            return year_view(r)
        out = {k: r[k] for k in ("id", "spread", "question", "cards", "created")}
        out["result"] = llm.split_sections(r["text"], len(r["cards"])) if r["text"] else None
        return out

    @app.get("/api/boot")
    async def boot(user: dict = Depends(current_user)):
        try:
            scene = json.loads((ROOT / "assets/video/scene.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log.exception("scene.json не прочитан, беру настройки по умолчанию")
            scene = {}
        db.tasks.visit(user["id"])
        return {"me": me_view(user["id"], user["admin"]), "share_link": await ref_link(user["id"]),
                "invite_link": await ref_link(user["id"], "ref"), "tasks": db.tasks.list(user["id"]),
                "news": db.tasks.take_news(user["id"]), "deck": DECK, "spreads": SPREADS, "year_title": YEAR["title"],
                "images": find_assets("cards", IMG_EXT),
                "scene": {**scene, "video": find_assets("video", VIDEO_EXT).get("hands")}}

    @app.get("/api/me")
    async def me(user: dict = Depends(current_user)):
        return me_view(user["id"], user["admin"])

    @app.post("/api/readings")
    async def new_reading(body: NewReading, user: dict = Depends(current_user)):
        spread = SPREADS.get(body.spread)
        if not spread:
            raise fail(400, "spread", "Такого расклада нет.")
        question = " ".join(body.question.split()) if spread["question"] else ""
        if spread["question"] and len(question) < 3:
            raise fail(400, "question", "Напиши вопрос, хотя бы пару слов.")
        try:
            return view(db.create_reading(user["id"], body.spread, question, draw(body.spread)))
        except NeedPayment:
            raise fail(402, "payment", "Бесплатный расклад на сегодня уже сделан.") from None

    @app.post("/api/readings/{rid}/interpret")
    async def interpret(rid: int, user: dict = Depends(current_user)):
        # Замок: два запроса на один расклад не вызовут нейросеть дважды
        lock = locks.setdefault(rid, asyncio.Lock())
        try:
            async with lock:
                r = db.reading(rid, user["id"])
                if not r:
                    raise fail(404, "reading", "Расклад не найден.")
                use = lambda u: db.add_usage(rid, cfg.ai_model, u)
                year = r["spread"] == "year"
                if not r["text"]:
                    try:
                        text = await (llm.interpret_year(cfg, r, False, use) if year else llm.interpret(cfg, r, use))
                    except llm.LLMError:
                        raise fail(502, "llm", "Толкование не пришло. Карты сохранены, "
                                               "повторный запрос бесплатный.") from None
                    db.save_text(rid, text)
                    r["text"] = text
                if year and db.year_paid(user["id"]) and not db.year(user["id"])["text"]:
                    try:
                        db.save_year_text(user["id"], await llm.interpret_year(cfg, r, True, use))
                    except llm.LLMError:
                        raise fail(502, "llm", "Толкование года не пришло. Оплата и карты сохранены, "
                                               "повторный запрос бесплатный.") from None
                return view(r)
        finally:
            if not lock.locked():
                locks.pop(rid, None)

    @app.post("/api/readings/{rid}/share")
    async def share_reading(rid: int, body: Share, user: dict = Depends(current_user)):
        r = db.reading(rid, user["id"])
        if not r:
            raise fail(404, "reading", "Расклад не найден.")
        if not r["text"]:
            raise fail(409, "no_text", "Сначала получи толкование, потом можно делиться.")
        r = shared(r)
        link = await ref_link(user["id"])
        if not link or not send_share:
            raise fail(502, "share", "Не получилось подготовить сообщение.")
        summary = llm.split_sections(r["text"], len(r["cards"]))["summary"]
        try:
            path = await asyncio.to_thread(share.cached, share_dir, r, await bot_name())
            url = f"{cfg.webapp_url}/share/{rid}-{share.token(secret, rid)}.jpg?v={int(path.stat().st_mtime)}"
            return {"id": await send_share(user["id"], url, share.caption(r, summary, body.show_question), link)}
        except Exception as e:  # приложение в ответ предложит обычную ссылку
            log.warning("Не подготовил сообщение «Поделиться»: %r", e)
            raise fail(502, "share", "Не получилось подготовить сообщение.") from None

    # Открыта без входа: картинку скачивает сам Telegram. Вопроса на ней нет, адрес не подобрать
    @app.get("/share/{name}")
    async def share_image(name: str):
        rid, _, sign = name.removesuffix(".jpg").partition("-")
        if not rid.isdecimal() or len(rid) > 15 or not hmac.compare_digest(
                share.token(secret, int(rid)).encode(), sign.encode()):
            raise fail(404, "image", "Картинка не найдена.")
        r = db.reading_any(int(rid))
        if not r or not bot_name:
            raise fail(404, "image", "Картинка не найдена.")
        path = await asyncio.to_thread(share.cached, share_dir, shared(r), await bot_name())
        return FileResponse(path, media_type="image/jpeg")

    @app.get("/api/readings")
    async def history(before: int = 0, user: dict = Depends(current_user)):
        return [view(r) for r in db.history(user["id"], before)]

    def tasks_view(user: dict) -> dict:
        return {"tasks": db.tasks.list(user["id"]), "news": db.tasks.take_news(user["id"]),
                "me": me_view(user["id"], user["admin"])}

    @app.get("/api/tasks")
    async def tasks(user: dict = Depends(current_user)):
        db.tasks.visit(user["id"])  # приложение могли не закрывать с вечера
        return tasks_view(user)

    @app.post("/api/tasks/subscribe/check")
    async def check_subscribe(user: dict = Depends(current_user)):
        channel = db.tasks.config()["channel"]
        if not db.tasks.has_subscribed(user["id"]):
            if not channel or not is_member:
                raise fail(409, "task", "Это задание сейчас недоступно.")
            try:
                ok = await is_member(channel, user["id"])
            except Exception as e:
                log.warning("Не проверил подписку на %s: %s", channel, e)
                raise fail(502, "task", "Telegram не дал проверить подписку. Попробуй чуть позже.") from None
            if not ok:
                raise fail(409, "task", f"Подписки пока нет. Подпишись на {channel} и нажми «Проверить» ещё раз.")
            db.tasks.subscribed(user["id"])
        return tasks_view(user)

    @app.post("/api/invoice")
    async def invoice(user: dict = Depends(current_user)):
        price = db.price
        if db.free_left(user) or user["credits"] > 0:  # не даём заплатить тому, у кого расклад уже есть
            return {"link": None, "price": price, "available": True}
        if cfg.dev:
            db.add_payment(f"dev-{db.stats()['payments'] + 1}", user["id"], price)
            return {"link": None, "price": price}
        return {"link": await make_invoice(price), "price": price}

    @app.post("/api/year")
    async def open_year(user: dict = Depends(current_user)):
        """Открывает подарок. Повторный вызов отдаёт тот же расклад."""
        if not db.year(user["id"]) and not db.year_conf()["on"]:
            raise fail(409, "year", "Подарок сейчас недоступен.")
        return view(db.open_year(user["id"], draw("year")))

    @app.post("/api/year/invoice")
    async def year_invoice(user: dict = Depends(current_user)):
        if not db.year(user["id"]):
            raise fail(409, "year", "Сначала открой подарок.")
        price = db.year_conf()["price"]
        if db.year_paid(user["id"]):
            return {"link": None, "price": price, "available": True}
        if cfg.dev:
            db.add_payment(f"dev-{db.stats()['payments'] + 1}", user["id"], price, "year")
            return {"link": None, "price": price}
        return {"link": await make_invoice(price, "year"), "price": price}

    @app.get("/api/admin/stats")
    async def stats(user: dict = Depends(admin)):
        return {**db.stats(), "price": db.price, "year": {**db.year_conf(), **db.year_stats()}, "token_prices": db.token_prices, "money": db.money(), "images": len(DECK.keys() & find_assets("cards", IMG_EXT).keys()),
                "video": "hands" in find_assets("video", VIDEO_EXT)}

    @app.post("/api/admin/price")
    async def set_price(body: Price, user: dict = Depends(admin)):
        db.set_price(body.price)
        return {"price": db.price}

    @app.post("/api/admin/year")
    async def set_year(body: YearConf, user: dict = Depends(admin)):
        db.set_year_conf(body.price, body.on)
        return {**db.year_conf(), **db.year_stats()}

    @app.post("/api/admin/token-prices")
    async def set_token_prices(body: TokenPrices, user: dict = Depends(admin)):
        db.set_token_prices(body.input, body.output)
        return {"token_prices": db.token_prices, "money": db.money()}

    @app.get("/api/admin/tasks")
    async def admin_tasks(user: dict = Depends(admin)):
        return {"conf": db.tasks.config(), "stats": db.tasks.stats()}

    @app.post("/api/admin/tasks")
    async def save_tasks(body: TasksConf, user: dict = Depends(admin)):
        try:
            channel = clean_channel(body.channel)
        except ValueError:
            raise fail(400, "channel", "Канал пишется так: @username или ссылка t.me/username.") from None
        db.tasks.save(body.model_dump(), channel)
        # Настройки уже сохранены, а о проблеме с каналом предупреждаем
        problem = await channel_problem(channel) if channel and body.subscribe.on and channel_problem else None
        return {"conf": db.tasks.config(), "stats": db.tasks.stats(), "problem": problem}

    @app.get("/api/admin/posts")
    async def admin_posts(user: dict = Depends(admin)):
        return posts.view()

    @app.post("/api/admin/posts")
    async def save_posts(body: PostsConf, user: dict = Depends(admin)):
        try:
            channel = clean_channel(body.channel)
        except ValueError:
            raise fail(400, "channel", "Канал пишется так: @username или ссылка t.me/username.") from None
        try:
            slots = {k: (body.slots[k].on, clean_time(body.slots[k].time)) for k in KINDS}
        except (KeyError, ValueError):
            raise fail(400, "time", "Время пишется так: 09:00.") from None
        on = any(s[0] for s in slots.values())
        if on and not channel:
            raise fail(400, "channel", "Впиши канал или группу, куда выкладывать посты.")
        posts.save(channel, slots)
        problem = await posts.problem(channel) if on and posts.problem else None
        return {**posts.view(), "problem": problem}

    @app.post("/api/admin/posts/draft")
    async def draft_post(body: PostDraft, user: dict = Depends(admin)):
        """Готовит пост и показывает его в админке. В канал ничего не уходит."""
        if body.kind not in KINDS or not posts.send:
            raise fail(400, "post", "Посты можно готовить только в настоящем боте.")
        try:
            d = await posts.draft(body.kind)
        except llm.LLMError as e:
            log.warning("Пост не готов: %s", e)
            raise fail(502, "llm", "Нейросеть не ответила как надо. Попробуй ещё раз.") from None
        return {**d, "image": "data:image/jpeg;base64," + base64.b64encode(d["image"]).decode()}

    @app.post("/api/admin/posts/send")
    async def send_draft(body: PostSend, user: dict = Depends(admin)):
        d = posts.drafts.get(body.id)
        if not d:
            raise fail(409, "draft", "Этот пост уже отправлен или устарел. Подготовь новый.")
        if not body.to_me and not posts.config()["channel"]:
            raise fail(400, "channel", "Сначала впиши канал или группу и сохрани.")
        try:
            if body.to_me:
                await posts.send(user["id"], d["image"], d["words"])
            else:
                await posts.publish_draft(body.id)
        except NotSent as e:
            log.warning("Пост не отправлен: %s", e)
            raise fail(502, "send", "Не получилось прислать. Нажми /start у бота и попробуй снова." if body.to_me else
                       "Telegram не принял пост. Проверь, что бот админ канала с правом публикации.") from None
        except Exception as e:
            log.warning("Telegram не подтвердил отправку: %r", e)
            raise fail(502, "unknown", "Telegram не ответил. Проверь, вышел ли пост, прежде чем отправлять снова.") from None
        return posts.view()

    @app.get("/api/admin/balance")
    async def balance(user: dict = Depends(admin)):
        try:
            return {"balance": await asyncio.to_thread(llm.get_balance, cfg) if cfg.ai_key else None, "error": None}
        except llm.LLMError as e:
            log.warning("Баланс ProxyAPI не получен: %s", e)
            return {"balance": None, "error": "Не получен. Включи «Запрос баланса» в настройках ключа ProxyAPI."}

    @app.get("/api/admin/users")
    async def users(q: str = "", offset: int = 0, user: dict = Depends(admin)):
        return db.users(q, max(offset, 0))

    @app.post("/api/admin/grant")
    async def grant(body: Grant, user: dict = Depends(admin)):
        if not db.grant(body.user_id, body.amount):
            raise fail(404, "user", "Пользователь не найден.")
        return {"credits": db.user(body.user_id)["credits"]}

    @app.get("/")
    async def index():
        web = ROOT / "webapp"
        ver = max(int(f.stat().st_mtime) for f in web.iterdir())
        html = (web / "index.html").read_text(encoding="utf-8").replace("__V__", str(ver))
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    app.mount("/assets", StaticFiles(directory=ROOT / "assets"), name="assets")
    app.mount("/web", StaticFiles(directory=ROOT / "webapp"), name="web")
    return app
