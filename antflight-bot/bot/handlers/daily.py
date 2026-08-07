"""/daily и /alerts — подписки на рассылки."""

from __future__ import annotations

import re

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from bot.db.queries import Database
from bot.services.alerts import AlertService
from bot.services.scoring import SCORE_GO

router = Router(name="daily")

TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")

DAILY_USAGE = (
    "<code>/daily on 08:00</code> — утренняя сводка, "
    "<code>/daily off</code> — отключить.\n"
    "Время в часовом поясе твоей точки, не сервера."
)
ALERTS_USAGE = "<code>/alerts on</code> или <code>/alerts off</code>."
NO_LOCATION = "Сначала точка: /start или <code>/place Москва</code>."


@router.message(Command("daily"))
async def cmd_daily(
    message: Message, command: CommandObject, db: Database, alerts: AlertService
) -> None:
    args = (command.args or "").split()
    if not args or args[0] not in ("on", "off"):
        await message.answer(DAILY_USAGE)
        return

    user = await db.get_user(message.from_user.id)
    if args[0] == "off":
        await db.set_daily(message.from_user.id, False)
        alerts.cancel_daily(message.from_user.id)
        await message.answer("Утренняя сводка отключена.")
        return

    if user is None or not user.has_location:
        await message.answer(NO_LOCATION)
        return

    daily_time = args[1] if len(args) > 1 else user.daily_time
    if not TIME_RE.match(daily_time):
        await message.answer("Время в формате ЧЧ:ММ, например <code>/daily on 08:00</code>.")
        return

    await db.set_daily(message.from_user.id, True, daily_time)
    alerts.schedule_daily(await db.get_user(message.from_user.id))

    tz = user.timezone or "UTC"
    await message.answer(f"Буду присылать сводку в {daily_time} ({tz}).")


@router.message(Command("alerts"))
async def cmd_alerts(
    message: Message, command: CommandObject, db: Database, alerts: AlertService
) -> None:
    arg = (command.args or "").strip()
    if arg not in ("on", "off"):
        await message.answer(ALERTS_USAGE)
        return

    await db.ensure_user(message.from_user.id)
    await db.set_alerts(message.from_user.id, arg == "on")

    if arg == "on":
        await message.answer(
            f"Внеплановые пуши включены: напишу, когда какой-нибудь вид "
            f"перевалит за {SCORE_GO}%. Одна пара «день + вид» — ровно один раз."
        )
    else:
        await message.answer("Внеплановые пуши отключены.")
