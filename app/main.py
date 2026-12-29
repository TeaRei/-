"""Запуск бота и сайта одной командой: python -m app.main"""
import asyncio
import logging
import signal

import uvicorn

from .api import create_app
from .config import ConfigError, load
from .db import DB
from .posts import Posts

log = logging.getLogger("tarot")


async def serve(app, cfg):
    try:
        await uvicorn.Server(uvicorn.Config(app, host=cfg.host, port=cfg.port, log_level="info")).serve()
    except SystemExit:  # так uvicorn сообщает, что не смог занять адрес, причина уже в логе строкой выше
        raise ConfigError(f"Сайт не запустился на {cfg.host}:{cfg.port}. Поставь HOST=0.0.0.0 и проверь PORT: "
                          "нужен порт, который указан в настройках домена.") from None


async def run(cfg):
    db = DB(cfg.db_path, cfg.default_price)
    log.info("Сайт: %s:%s. База: %s", cfg.host, cfg.port, cfg.db_path)
    log.info("Нейросеть: %s, модель %s", cfg.ai_url, cfg.ai_model)

    if cfg.dev:
        log.info("Режим просмотра: http://127.0.0.1:%s", cfg.port)
        return await serve(create_app(cfg, db, posts=Posts(cfg, db)), cfg)

    from . import bot as tg
    bot, dp = tg.build(cfg, db)
    tasks = []
    # При остановке хостингом uvicorn завершается сам, а мы успеваем закрыть соединение с Telegram
    signal.signal(signal.SIGTERM, lambda *_: None)
    try:
        posts = Posts(cfg, db, lambda *a: tg.send_post(bot, *a), lambda: tg.bot_name(bot),
                      lambda ch: tg.post_problem(bot, ch))
        web = create_app(cfg, db, lambda price, kind="reading": tg.make_invoice(bot, price, kind),
                         lambda *a: tg.send_share(bot, *a), lambda: tg.bot_name(bot),
                         lambda ch, uid: tg.is_member(bot, ch, uid), lambda ch: tg.channel_problem(bot, ch), posts)
        tasks = [asyncio.create_task(serve(web, cfg)),
                 asyncio.create_task(dp.start_polling(bot, handle_signals=False))]
        # Описание и кнопка ставятся параллельно, чтобы не задерживать запуск
        texts = asyncio.create_task(tg.setup(bot, cfg))
        # Если упала одна половина, останавливаем обе: хостинг перезапустит процесс целиком
        side = [texts, asyncio.create_task(posts.run()), asyncio.create_task(tg.check_group(bot, cfg.group))]
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        tasks += side
        for t in done:
            t.result()
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await bot.session.close()


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        asyncio.run(run(load()))
    except ConfigError as e:
        raise SystemExit(f"ОШИБКА НАСТРОЕК. {e}") from None


if __name__ == "__main__":
    main()
