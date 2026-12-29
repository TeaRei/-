"""Telegram-бот: приветствие, кнопка мини-аппа, оплата Stars, возвраты."""
import asyncio
import logging
import re

from aiogram import Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramNotFound, TelegramRetryAfter
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (BotCommand, BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup, InlineQueryResultPhoto, LabeledPrice,
                           MenuButtonWebApp, Message, PreCheckoutQuery, WebAppInfo)

from .posts import NotSent

log = logging.getLogger("tarot.bot")
PAYLOADS = {"reading": "reading:1", "year": "year:2027"}

# Это Telegram показывает в пустом чате под заголовком «Что умеет этот бот?», ещё до /start
DESCRIPTION = (
    "Расклады таро с толкованием под твой вопрос.\n\n"
    "• Карта дня\n• Ответ на вопрос одной картой\n• Прошлое, настоящее, будущее\n"
    "• Подробный разбор на пять карт\n\n"
    "Один расклад в день бесплатно. Жми «Запустить».")
SHORT_DESCRIPTION = "Расклады таро с толкованием. Один в день бесплатно."
MENU_TEXT = "Расклад"
WELCOME = (
    "Привет! Колода уже перемешана.\n\n"
    "Задай вопрос, вытяни карты и получи толкование. "
    "{balance}")


def balance_text(db, uid: int) -> str:
    """Сколько раскладов доступно прямо сейчас. Цену пишем, только если они кончились."""
    u = db.user(uid)
    n = u["credits"] + db.free_left(u)
    if u["credits"]:
        return f"Тебе доступно раскладов: {n}. Платить за них не нужно."
    if n:
        return "Твой бесплатный расклад на сегодня ждёт тебя."
    return f"Бесплатный расклад вернётся в 00:00 по Москве, а сейчас расклад стоит {db.price} ⭐."


async def make_invoice(bot: Bot, price: int, kind: str = "reading") -> str:
    title, about = {"reading": ("Расклад таро", "Один расклад с толкованием"),
                    "year": ("Расклад на 2027 год", "Карты и толкование с февраля по декабрь")}[kind]
    return await bot.create_invoice_link(
        title=title, description=about, payload=PAYLOADS[kind],
        provider_token="", currency="XTR", prices=[LabeledPrice(label="Расклад", amount=price)])


async def send_share(bot: Bot, user_id: int, photo: str, caption: str, link: str) -> str:
    """Готовит сообщение, которое пользователь отправит другу из мини-аппа. Возвращает номер для shareMessage."""
    ready = await bot.save_prepared_inline_message(
        user_id=user_id,
        result=InlineQueryResultPhoto(
            id="reading", photo_url=photo, thumbnail_url=photo, photo_width=1080, photo_height=1350, caption=caption,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="Сделать свой расклад", url=link)]])),
        allow_user_chats=True, allow_group_chats=True, allow_channel_chats=True)
    return ready.id


async def bot_name(bot: Bot) -> str:
    return (await bot.me()).username  # get_me, ответ запоминается


def parse_ref(args):
    """/start ref_123 → (123, "ref"), /start share_123 → (123, "share")"""
    if args == "channel":  # кнопка под постом в канале
        return None, "channel"
    m = re.fullmatch(r"(ref|share)_([0-9]{1,15})", args or "")
    return (int(m[2]), m[1]) if m else (None, "")


async def is_member(bot: Bot, channel: str, user_id: int) -> bool:
    m = await bot.get_chat_member(chat_id=channel, user_id=user_id)
    return m.status in ("creator", "administrator", "member") or (m.status == "restricted" and m.is_member)


async def channel_problem(bot: Bot, channel: str):
    """Почему подписку на канал не получится проверить. None, если всё в порядке."""
    try:
        me = await bot.get_chat_member(chat_id=channel, user_id=bot.id)
    except Exception as e:
        log.warning("Канал %s недоступен боту: %s", channel, e)
        return "Бот не видит этот канал. Проверь имя и добавь бота в админы канала."
    return None if me.status == "administrator" else "Добавь бота в админы канала, иначе он не проверит подписку."


async def send_post(bot: Bot, chat, image: bytes, caption: str) -> int:
    """Пост с картинкой и кнопкой в канал или, для примера, в личку админу."""
    link = f"https://t.me/{await bot_name(bot)}?start=channel"
    try:
        m = await bot.send_photo(
            chat_id=chat, photo=BufferedInputFile(image, "taro.jpg"), caption=caption, parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔮 Сделать свой расклад", url=link)]]))
    except (TelegramBadRequest, TelegramForbiddenError, TelegramNotFound, TelegramRetryAfter) as e:
        raise NotSent(f"Telegram не принял пост: {e}") from e
    return m.message_id


async def post_problem(bot: Bot, channel: str):
    """Почему бот не сможет писать в канал. None, если всё в порядке."""
    try:
        chat = await bot.get_chat(chat_id=channel)
        me = await bot.get_chat_member(chat_id=channel, user_id=bot.id)
    except Exception as e:
        log.warning("%s недоступен боту: %s", channel, e)
        return "Бот не видит этот канал или группу. Проверь имя и добавь туда бота админом."
    if chat.type != "channel":  # в группе хватает того, что бот в ней состоит
        return None if me.status in ("administrator", "member") else "Добавь бота в группу, лучше сразу админом."
    if me.status != "administrator" or not getattr(me, "can_post_messages", False):
        return "Сделай бота админом канала с правом публиковать сообщения."
    return None


def is_join_or_leave(m, group: str) -> bool:
    """Строчка «вступил в группу» или «покинул группу» именно в нашей группе."""
    name = getattr(m.chat, "username", None) or ""
    return name.lower() == group.lower() and bool(
        getattr(m, "new_chat_members", None) or getattr(m, "left_chat_member", None))


async def sweep(m) -> bool:
    """Удаляет служебную строчку. Неудача попадает в лог, но боту не мешает."""
    for attempt in range(2):
        try:
            await m.delete()
            return True
        except TelegramRetryAfter as e:  # вступило сразу много людей
            if attempt or e.retry_after > 60:
                break
            await asyncio.sleep(e.retry_after)
        except Exception as e:
            log.warning("Не удалил сообщение о входе или выходе: %s. Проверь, что бот админ группы "
                        "с правом «Удаление сообщений».", e)
            return False
    log.warning("Telegram просит подождать, одно сообщение о входе или выходе осталось в группе.")
    return False


async def check_group(bot: Bot, group: str):
    """При запуске пишет в лог, сможет ли бот убирать служебные сообщения."""
    try:
        me = await bot.get_chat_member(chat_id="@" + group, user_id=bot.id)
    except Exception as e:
        return log.warning("Уборка в группе: бот не видит @%s (%s). Добавь его туда админом.", group, e)
    if me.status == "administrator" and getattr(me, "can_delete_messages", False):
        log.info("Уборка в группе @%s работает.", group)
    else:
        log.warning("Уборка в группе @%s не работает: сделай бота админом с правом «Удаление сообщений».", group)


def build(cfg, db):
    bot, dp, r = Bot(cfg.bot_token), Dispatcher(), Router()
    dp.include_router(r)

    def open_kb(text: str, hash_: str = ""):
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=text, web_app=WebAppInfo(url=cfg.webapp_url + "/" + hash_))]])

    @r.message(lambda m: is_join_or_leave(m, cfg.group))
    async def tidy(m: Message):
        await sweep(m)

    @r.message(CommandStart())
    async def start(m: Message, command: CommandObject):
        db.register(m.from_user.id, m.from_user.full_name, m.from_user.username or "", *parse_ref(command.args))
        await m.answer(WELCOME.format(balance=balance_text(db, m.from_user.id)), reply_markup=open_kb("Сделать расклад"))

    @r.message(Command("admin"), F.from_user.id.in_(cfg.admin_ids))
    async def admin(m: Message):
        await m.answer("Админка:", reply_markup=open_kb("Открыть админку", "?screen=admin"))

    @r.message(Command("paysupport"))
    async def paysupport(m: Message):
        await m.answer(f"Вопросы по оплате: напиши @{cfg.support} и приложи номер платежа из сообщения об оплате.")

    @r.message(Command("terms"))
    async def terms(m: Message):
        await m.answer("Расклады носят развлекательный характер и не заменяют консультацию врача, юриста, "
                       "психолога или финансового специалиста. Купленный расклад не сгорает. "
                       "Вопросы по оплате: /paysupport")

    @r.message(Command("refund"), F.from_user.id.in_(cfg.admin_ids))
    async def refund(m: Message, command: CommandObject):
        charge = (command.args or "").strip()
        p = db.payment(charge)
        if not p:
            return await m.answer("Формат: /refund номер_платежа. Такой платёж не найден.")
        if p["refunded"]:
            return await m.answer("Этот платёж уже возвращён.")
        try:
            await bot.refund_star_payment(user_id=p["user_id"], telegram_payment_charge_id=charge)
        except TelegramBadRequest as e:
            return await m.answer(f"Telegram не вернул платёж: {e.message}")
        db.mark_refunded(charge)
        await m.answer(f"Вернул {p['stars']} ⭐ пользователю {p['user_id']}.")

    @r.pre_checkout_query()
    async def pre_checkout(q: PreCheckoutQuery):
        error = None
        if q.currency != "XTR" or q.invoice_payload not in PAYLOADS.values():
            error = "Счёт устарел, открой расклад заново."
        elif q.invoice_payload == PAYLOADS["year"] and db.year_paid(q.from_user.id):
            error = "Расклад на год у тебя уже открыт, платить второй раз не нужно."
        await q.answer(ok=error is None, error_message=error)

    @r.message(F.successful_payment)
    async def paid(m: Message):
        p = m.successful_payment
        year = p.invoice_payload == PAYLOADS["year"]
        if db.add_payment(p.telegram_payment_charge_id, m.from_user.id, p.total_amount, "year" if year else "reading"):
            await m.answer(("Оплата прошла, все месяцы 2027 года открыты." if year else "Оплата прошла, расклад твой.")
                           + f"\nНомер платежа: {p.telegram_payment_charge_id}",
                           reply_markup=open_kb("Открыть расклад на год", "?screen=year") if year else open_kb("Сделать расклад"))

    @r.message(F.chat.type == "private")
    async def other(m: Message):
        await m.answer("Расклады живут в приложении:", reply_markup=open_kb("Открыть"))

    return bot, dp


async def setup(bot: Bot, cfg):
    """Тексты и кнопка меню. Меняет только то, что отличается: Telegram ограничивает частоту таких запросов.

    Любая неудача здесь попадает в лог, но бота не останавливает.
    """
    commands = [BotCommand(command="start", description="Сделать расклад"),
                BotCommand(command="paysupport", description="Вопросы по оплате"),
                BotCommand(command="terms", description="Условия")]
    url = cfg.webapp_url + "/"

    async def description():
        if (await bot.get_my_description()).description != DESCRIPTION:
            await bot.set_my_description(DESCRIPTION)

    async def short_description():
        if (await bot.get_my_short_description()).short_description != SHORT_DESCRIPTION:
            await bot.set_my_short_description(SHORT_DESCRIPTION)

    async def command_list():
        now = [(c.command, c.description) for c in await bot.get_my_commands()]
        if now != [(c.command, c.description) for c in commands]:
            await bot.set_my_commands(commands)

    async def menu_button():
        now = await bot.get_chat_menu_button()
        if not (isinstance(now, MenuButtonWebApp) and now.text == MENU_TEXT and now.web_app.url == url):
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(text=MENU_TEXT, web_app=WebAppInfo(url=url)))

    for title, step in (("описание", description), ("короткое описание", short_description),
                        ("список команд", command_list), ("кнопку меню", menu_button)):
        try:
            await step()
        except TelegramRetryAfter as e:
            log.warning("Telegram просит подождать %s сек., %s обновлю при следующем запуске. Бот работает.",
                        e.retry_after, title)
        except Exception as e:  # тексты не важнее работающего бота
            log.warning("Не получилось обновить %s: %s. Бот работает.", title, e)
