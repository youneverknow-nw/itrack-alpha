"""Планировщик: утренние сводки и часовая проверка порога.

Два джоба в AsyncIOScheduler. Утренний — по одному на подписчика, в его
таймзоне. Часовой — один общий, обходит всех с alerts_enabled.
"""

from __future__ import annotations

import datetime as dt
import logging
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from bot.db.queries import SOURCE_SCORE, Database, User
from bot.services.brief import alert_text
from bot.services.forecast import Forecaster
from bot.services.http import ServiceUnavailable
from bot.services.scoring import SCORE_GO

log = logging.getLogger(__name__)

DAILY_JOB_PREFIX = "daily-"
HOURLY_JOB_ID = "hourly-check"

# Часовая проверка смотрит ближайшие сутки: сегодня и завтра.
ALERT_HORIZON_DAYS = 2


class AlertService:
    def __init__(
        self,
        bot: Bot,
        db: Database,
        forecaster: Forecaster,
        scheduler: AsyncIOScheduler,
    ) -> None:
        self._bot = bot
        self._db = db
        self._forecaster = forecaster
        self._scheduler = scheduler

    # ---------------------------------------------------------------- запуск --

    async def start(self) -> None:
        # Сначала start(), потом add_job. У незапущенного планировщика задания
        # копятся в _pending_jobs мимо хранилища, и там не работают ни
        # replace_existing, ни get_job: перепланирование плодило бы дубли,
        # а отмена молча не находила бы что отменять.
        self._scheduler.start()

        self._scheduler.add_job(
            self.hourly_check,
            IntervalTrigger(hours=1),
            id=HOURLY_JOB_ID,
            replace_existing=True,
            max_instances=1,      # прогон не должен наезжать на предыдущий
            coalesce=True,        # проспали час — делаем один прогон, а не пять
        )
        for user in await self._db.daily_subscribers():
            self.schedule_daily(user)
        log.info("планировщик запущен")

    # ------------------------------------------------------- утренняя сводка --

    def schedule_daily(self, user: User) -> None:
        """Пересоздаёт джоб пользователя. Вызывается при смене точки и времени:
        и то и другое двигает момент отправки."""
        job_id = f"{DAILY_JOB_PREFIX}{user.tg_id}"
        if not user.daily_enabled or not user.has_location:
            self.cancel_daily(user.tg_id)
            return

        hour, minute = (int(p) for p in user.daily_time.split(":"))
        self._scheduler.add_job(
            self.send_daily,
            CronTrigger(hour=hour, minute=minute, timezone=_tz(user.timezone)),
            id=job_id,
            args=[user.tg_id],
            replace_existing=True,
            misfire_grace_time=3600,  # бот лежал полчаса — сводка всё равно уйдёт
        )

    def cancel_daily(self, tg_id: int) -> None:
        job_id = f"{DAILY_JOB_PREFIX}{tg_id}"
        if self._scheduler.get_job(job_id) is not None:
            self._scheduler.remove_job(job_id)

    async def send_daily(self, tg_id: int) -> None:
        user = await self._db.get_user(tg_id)
        if user is None or not user.has_location or not user.daily_enabled:
            return
        try:
            forecast = await self._forecaster.for_point(
                user.lat,
                user.lon,
                place=user.place_name or "точка",
                country_code=user.country_code,
                tg_id=user.tg_id,
                habitat=user.habitat,
            )
        except ServiceUnavailable as exc:
            await self._send(tg_id, exc.user_message)
            return
        await self._send(tg_id, forecast.text())

    # ------------------------------------------------------ часовая проверка --

    async def hourly_check(self) -> None:
        for user in await self._db.alert_subscribers():
            try:
                await self._check_user(user)
            except ServiceUnavailable:
                # Погода отвалилась — молча ждём следующего часа. Будить
                # человека сообщением «сервис недоступен» посреди дня незачем.
                log.warning("часовая проверка пропущена для %s: погода недоступна", user.tg_id)
            except Exception:  # noqa: BLE001 — один упавший не должен ронять обход
                log.exception("часовая проверка упала на пользователе %s", user.tg_id)

    async def _check_user(self, user: User) -> None:
        forecast = await self._forecaster.for_point(
            user.lat,
            user.lon,
            place=user.place_name or "точка",
            country_code=user.country_code,
            tg_id=user.tg_id,
            habitat=user.habitat,
        )
        horizon = _dates_ahead(forecast.today, ALERT_HORIZON_DAYS)

        for scored in forecast.selection.all_scored:
            day = next(
                (d for d in scored.days if d.date in horizon and d.score >= SCORE_GO), None
            )
            if day is None:
                continue

            # Вставка и проверка одним запросом: между «проверить» и «записать»
            # успевает влезть параллельный прогон, и пуш уходит дважды.
            if not await self._db.mark_alert_sent(user.tg_id, day.date, scored.species.id):
                continue

            # Тот же момент фиксирует лёт для рефрактерного периода — иначе бот
            # будет обещать «выходи» три дня подряд там, где лететь уже некому.
            await self._db.record_flight_event(
                user.lat, user.lon, scored.species.id, day.date, SOURCE_SCORE
            )
            await self._send(user.tg_id, alert_text(forecast.weather, forecast.place, scored))

    # ------------------------------------------------------------- отправка --

    async def _send(self, tg_id: int, text: str) -> None:
        try:
            await self._bot.send_message(tg_id, text, parse_mode="HTML")
        except TelegramForbiddenError:
            # Человек заблокировал бота — снимаем с рассылки, чтобы не долбиться.
            log.info("%s заблокировал бота, отключаю рассылки", tg_id)
            await self._db.set_daily(tg_id, False)
            await self._db.set_alerts(tg_id, False)
            self.cancel_daily(tg_id)
        except Exception:  # noqa: BLE001
            log.exception("не удалось отправить сообщение %s", tg_id)


def _tz(name: str | None) -> ZoneInfo:
    """Таймзона точки. При кривом имени — UTC, но с записью в лог: молча
    сдвинуть человеку утреннюю сводку на три часа хуже, чем сказать об этом."""
    if not name:
        return ZoneInfo("UTC")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        log.warning("неизвестная таймзона %r, беру UTC", name)
        return ZoneInfo("UTC")


def _dates_ahead(today: str, days: int) -> set[str]:
    start = dt.date.fromisoformat(today)
    return {(start + dt.timedelta(days=i)).isoformat() for i in range(days)}
