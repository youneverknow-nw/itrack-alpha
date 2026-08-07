"""/start — вход в мастер настройки точки, и /help."""

from __future__ import annotations

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from bot.db.queries import Database
from bot.handlers.setup import start_setup

router = Router(name="start")

WELCOME = (
    "Считаю вероятность брачного лёта по погоде и видам твоей точки.\n\n"
    "Настройка в три шага: город → точное место → сводка. "
    "Полминуты, дальше достаточно писать <code>готов</code>."
)

HELP = (
    "<b>Настройка</b>\n"
    "/start — мастер: город, точное место, сводка\n"
    "/place &lt;место&gt; — сменить точку сразу: город или адрес\n"
    "/habitat — что вокруг: лес, город, луг\n\n"
    "<b>Прогноз</b>\n"
    "<code>готов</code> или /ready — сводка на сегодня\n"
    "/species — все виды точки со скорами\n"
    "/trip &lt;место&gt; — разовая сводка по другой точке\n\n"
    "<b>Рассылки</b>\n"
    "/daily on 08:00 — утренняя сводка\n"
    "/alerts on|off — пуш при пересечении порога"
)


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, db: Database) -> None:
    await db.ensure_user(message.from_user.id)
    await message.answer(WELCOME)
    await start_setup(message, state)


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(HELP)
