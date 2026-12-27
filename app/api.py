"""HTTP API мини-аппа и раздача статики."""
import asyncio
import json
import logging

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import llm
from .auth import check_init_data
from .config import ROOT
from .db import NeedPayment
from .deck import DECK, SPREADS, draw

log = logging.getLogger("tarot.api")
IMG_EXT = (".webp", ".png", ".jpg", ".jpeg")
VIDEO_EXT = (".mp4", ".webm")


class NewReading(BaseModel):
    spread: str
    question: str = Field("", max_length=500)


class Price(BaseModel):
    price: int = Field(ge=1, le=10000)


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


def create_app(cfg, db, make_invoice=None) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    locks: dict = {}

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
        return {"free": db.free_left(u), "credits": u["credits"], "price": db.price, "admin": is_admin}

    def view(r: dict) -> dict:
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
        return {"me": me_view(user["id"], user["admin"]), "deck": DECK, "spreads": SPREADS,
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
                if not r["text"]:
                    try:
                        text = await llm.interpret(cfg, r)
                    except llm.LLMError:
                        raise fail(502, "llm", "Толкование не пришло. Карты сохранены, "
                                               "повторный запрос бесплатный.") from None
                    db.save_text(rid, text)
                    r["text"] = text
                return view(r)
        finally:
            if not lock.locked():
                locks.pop(rid, None)

    @app.get("/api/readings")
    async def history(before: int = 0, user: dict = Depends(current_user)):
        return [view(r) for r in db.history(user["id"], before)]

    @app.post("/api/invoice")
    async def invoice(user: dict = Depends(current_user)):
        price = db.price
        if cfg.dev:
            db.add_payment(f"dev-{db.stats()['payments'] + 1}", user["id"], price)
            return {"link": None, "price": price}
        return {"link": await make_invoice(price), "price": price}

    @app.get("/api/admin/stats")
    async def stats(user: dict = Depends(admin)):
        return {**db.stats(), "price": db.price, "images": len(DECK.keys() & find_assets("cards", IMG_EXT).keys()),
                "video": "hands" in find_assets("video", VIDEO_EXT)}

    @app.post("/api/admin/price")
    async def set_price(body: Price, user: dict = Depends(admin)):
        db.set_price(body.price)
        return {"price": db.price}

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
