"""Telegram-бот: приветствие, кнопка мини-аппа, оплата Stars, возвраты."""
import logging

from aiogram import Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice,
                           MenuButtonWebApp, Message, PreCheckoutQuery, WebAppInfo)

log = logging.getLogger("tarot.bot")
PAYLOAD = "reading:1"

# Это Telegram показывает в пустом чате под заголовком «Что умеет этот бот?», ещё до /start
DESCRIPTION = (
    "Расклады таро с толкованием под твой вопрос.\n\n"
    "• Карта дня\n• Ответ на вопрос одной картой\n• Прошлое, настоящее, будущее\n"
    "• Подробный разбор на пять карт\n\n"
    "Один расклад в день бесплатно. Жми «Запустить».")
WELCOME = (
    "Привет! Колода уже перемешана.\n\n"
    "Задай вопрос, вытяни карты и получи толкование. "
    "Один расклад в день бесплатно, каждый следующий стоит {price} ⭐.")


async def make_invoice(bot: Bot, price: int) -> str:
    return await bot.create_invoice_link(
        title="Расклад таро", description="Один расклад с толкованием", payload=PAYLOAD,
        provider_token="", currency="XTR", prices=[LabeledPrice(label="Расклад", amount=price)])


def build(cfg, db):
    bot, dp, r = Bot(cfg.bot_token), Dispatcher(), Router()
    dp.include_router(r)

    def open_kb(text: str, hash_: str = ""):
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=text, web_app=WebAppInfo(url=cfg.webapp_url + "/" + hash_))]])

    @r.message(CommandStart())
    async def start(m: Message):
        db.touch_user(m.from_user.id, m.from_user.full_name, m.from_user.username or "")
        await m.answer(WELCOME.format(price=db.price), reply_markup=open_kb("Сделать расклад"))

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
        ok = q.currency == "XTR" and q.invoice_payload == PAYLOAD
        await q.answer(ok=ok, error_message=None if ok else "Счёт устарел, открой расклад заново.")

    @r.message(F.successful_payment)
    async def paid(m: Message):
        p = m.successful_payment
        if db.add_payment(p.telegram_payment_charge_id, m.from_user.id, p.total_amount):
            await m.answer(f"Оплата прошла, расклад твой.\nНомер платежа: {p.telegram_payment_charge_id}",
                           reply_markup=open_kb("Сделать расклад"))

    @r.message(F.chat.type == "private")
    async def other(m: Message):
        await m.answer("Расклады живут в приложении:", reply_markup=open_kb("Открыть"))

    return bot, dp


async def setup(bot: Bot, cfg):
    """Тексты и кнопка меню. Вручную в BotFather их настраивать не нужно."""
    await bot.set_my_description(DESCRIPTION)
    await bot.set_my_short_description("Расклады таро с толкованием. Один в день бесплатно.")
    await bot.set_my_commands([BotCommand(command="start", description="Сделать расклад"),
                               BotCommand(command="paysupport", description="Вопросы по оплате"),
                               BotCommand(command="terms", description="Условия")])
    await bot.set_chat_menu_button(
        menu_button=MenuButtonWebApp(text="Расклад", web_app=WebAppInfo(url=cfg.webapp_url + "/")))
