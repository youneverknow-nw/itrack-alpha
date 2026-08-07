"""Точка входа: сборка зависимостей, регистрация роутеров, старт планировщика."""

from __future__ import annotations

import asyncio
import logging

import httpx
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from bot.config import get_settings
from bot.db.queries import Database
from bot.lock import AlreadyRunning, single_instance
from bot.handlers import daily, habitat, place, ready, setup, start
from bot.services.alerts import AlertService
from bot.services.forecast import Forecaster
from bot.services.gbif import GbifClient
from bot.services.landcover import LandcoverClient
from bot.services.geocode import GeocodeClient, NominatimClient
from bot.services.species import SpeciesCatalog
from bot.services.weather import WeatherClient

log = logging.getLogger(__name__)

COMMANDS = [
    BotCommand(command="start", description="Настроить точку заново"),
    BotCommand(command="ready", description="Сводка на сегодня"),
    BotCommand(command="place", description="Домашняя точка по городу"),
    BotCommand(command="trip", description="Разовая сводка по другой точке"),
    BotCommand(command="habitat", description="Что вокруг: город, лес, луг"),
    BotCommand(command="species", description="Все виды точки со скорами"),
    BotCommand(command="daily", description="Утренняя рассылка"),
    BotCommand(command="alerts", description="Внеплановые пуши"),
    BotCommand(command="help", description="Что бот умеет"),
]


async def run() -> None:
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )

    if not settings.bot_token.strip():
        # Иначе aiogram отвечает голым «Token is invalid!», по которому
        # непонятно, что чинить.
        raise SystemExit(
            "BOT_TOKEN пуст. Возьми токен у @BotFather и впиши его в .env:\n"
            "  BOT_TOKEN=1234567890:AA..."
        )

    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    db = await Database(settings.db_path).connect()
    catalog = SpeciesCatalog(settings.species_path)
    scheduler = AsyncIOScheduler()

    # Один пул соединений на все внешние сервисы: их три, и держать три
    # отдельных клиента на тонком клиенте незачем.
    async with httpx.AsyncClient(headers={"User-Agent": "antflight-bot (Telegram bot; OSM/Nominatim policy)"}) as http:
        weather = WeatherClient(http)
        geocoder = GeocodeClient(http)
        addresses = NominatimClient(http)
        gbif = GbifClient(http, db) if settings.gbif_enabled else None
        landcover = LandcoverClient(http, db)

        forecaster = Forecaster(weather, catalog, db, gbif, landcover)
        alerts = AlertService(bot, db, forecaster, scheduler)

        # FSM в памяти: мастер настройки живёт секунды, а внешнего
        # хранилища ради него на тонком клиенте держать незачем.
        dispatcher = Dispatcher(storage=MemoryStorage())
        # Зависимости раздаются через workflow_data: хендлеры получают их
        # аргументами, а не тянут глобали.
        dispatcher["db"] = db
        dispatcher["forecaster"] = forecaster
        dispatcher["geocoder"] = geocoder
        dispatcher["addresses"] = addresses
        dispatcher["alerts"] = alerts
        dispatcher["landcover"] = landcover

        # Порядок важен: setup ловит текст в состояниях мастера, поэтому идёт
        # раньше ready, который ловит слово «готов» без состояния.
        dispatcher.include_routers(
            start.router,
            setup.router,
            place.router,
            habitat.router,
            daily.router,
            ready.router,
        )

        if settings.mqtt_ready:
            # Модуль не импортируется вообще, пока флаг выключен.
            from bot.services.mqtt import MqttBridge

            forecaster = MqttBridge(settings).wrap(forecaster)
            dispatcher["forecaster"] = forecaster

        await bot.set_my_commands(COMMANDS)
        await alerts.start()

        try:
            log.info("бот запущен, база видов: %s", catalog.path)
            await dispatcher.start_polling(bot, allowed_updates=dispatcher.resolve_used_update_types())
        finally:
            scheduler.shutdown(wait=False)
            await db.close()
            await bot.session.close()


def main() -> None:
    settings = get_settings()
    lock_path = settings.db_path.with_suffix(".lock")

    try:
        with single_instance(lock_path):
            asyncio.run(run())
    except AlreadyRunning as exc:
        raise SystemExit(
            f"Бот уже запущен (PID {exc.owner}).\n"
            f"Два экземпляра перехватывают getUpdates друг у друга, и сообщения "
            f"теряются — поэтому второй не стартует.\n"
            f"Остановить работающий: kill {exc.owner}"
        ) from exc
    except KeyboardInterrupt:
        log.info("остановлен")
    # SystemExit намеренно не ловим: им поднимаются понятные сообщения
    # о кривом конфиге, и глотать их вместе с Ctrl+C нельзя.


if __name__ == "__main__":
    main()
