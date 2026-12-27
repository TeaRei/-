"""Запуск бота и сайта одной командой: python -m app.main"""
import asyncio
import logging

import uvicorn

from .api import create_app
from .config import load
from .db import DB


async def run():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load()
    db = DB(cfg.db_path, cfg.default_price)

    def server(app):
        return uvicorn.Server(uvicorn.Config(app, host=cfg.host, port=cfg.port, log_level="info"))

    if cfg.dev:
        print(f"\n  Режим просмотра: http://{cfg.host}:{cfg.port}\n")
        return await server(create_app(cfg, db)).serve()

    from . import bot as tg
    bot, dp = tg.build(cfg, db)
    await tg.setup(bot, cfg)
    web = server(create_app(cfg, db, lambda price: tg.make_invoice(bot, price)))
    polling = asyncio.create_task(dp.start_polling(bot, handle_signals=False))
    site = asyncio.create_task(web.serve())
    # Если упала одна половина, останавливаем обе: сервер перезапустит процесс целиком
    done, rest = await asyncio.wait({polling, site}, return_when=asyncio.FIRST_COMPLETED)
    for t in rest:
        t.cancel()
    await asyncio.gather(*rest, return_exceptions=True)
    await bot.session.close()
    for t in done:
        t.result()


if __name__ == "__main__":
    asyncio.run(run())
