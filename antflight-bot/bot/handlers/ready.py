"""/ready, «готов» и /species — мгновенная сводка по сохранённой точке."""

from __future__ import annotations

import html

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message

from bot.db.queries import Database
from bot.services.brief import (
    HABITAT_LABELS,
    human_date,
    score_flag,
    species_title,
    window_label,
)
from bot.services.forecast import Forecaster
from bot.services.http import ServiceUnavailable

router = Router(name="ready")

NO_LOCATION = (
    "Сначала точка: пришли геопозицию через /start "
    "или задай город — <code>/place Москва</code>."
)

# «готов», «готова», «Готов» — как человек напишет, так и поймаем.
READY_TEXT = F.text.regexp(r"(?i)^\s*гото[ва]{1,2}\s*$")


async def _answer_brief(message: Message, db: Database, forecaster: Forecaster) -> None:
    user = await db.get_user(message.from_user.id)
    if user is None or not user.has_location:
        await message.answer(NO_LOCATION)
        return

    try:
        forecast = await forecaster.for_point(
            user.lat,
            user.lon,
            place=user.place_name or "точка",
            country_code=user.country_code,
            tg_id=user.tg_id,
            habitat=user.habitat,
        )
    except ServiceUnavailable as exc:
        await message.answer(exc.user_message)
        return

    await message.answer(forecast.text())


@router.message(Command("ready"))
async def cmd_ready(message: Message, db: Database, forecaster: Forecaster) -> None:
    await _answer_brief(message, db, forecaster)


@router.message(READY_TEXT)
async def text_ready(message: Message, db: Database, forecaster: Forecaster) -> None:
    await _answer_brief(message, db, forecaster)


@router.message(Command("species"))
async def cmd_species(message: Message, db: Database, forecaster: Forecaster) -> None:
    """Все виды точки с текущими скорами и окнами, включая те, что ниже порога."""
    user = await db.get_user(message.from_user.id)
    if user is None or not user.has_location:
        await message.answer(NO_LOCATION)
        return

    try:
        forecast = await forecaster.for_point(
            user.lat,
            user.lon,
            place=user.place_name or "точка",
            country_code=user.country_code,
            tg_id=user.tg_id,
            habitat=user.habitat,
        )
    except ServiceUnavailable as exc:
        await message.answer(exc.user_message)
        return

    selection = forecast.selection
    head = f"📍 <b>{html.escape(forecast.place)}</b> · виды в сезоне"
    if user.habitat:
        head += f"\n<i>Биотоп: {HABITAT_LABELS[user.habitat]} — /habitat</i>"
    else:
        head += "\n<i>Биотоп не задан, считаю по всем видам региона — /habitat</i>"
    lines = [head]

    if not selection.all_scored:
        lines.append("Ни один вид из базы для этой точки сейчас не в сезон.")
    for scored in selection.all_scored:
        day = scored.best
        # Пометки короткие: строка и так длинная, а расшифровка идёт снизу.
        marks = ("~" if scored.habitat_mismatch else "") + (
            "*" if scored.unconfirmed_nearby else ""
        )
        suffix = f" {marks}" if marks else ""
        lines.append(
            f"{species_title(scored.species)} — {scored.score}% {score_flag(scored.score)} "
            f"({human_date(day.date)}, {window_label(day)}){suffix}"
        )

    for species in selection.no_flight:
        lines.append(f"{species_title(species)} — лёта маток нет")

    if selection.region_is_thin:
        lines.append(
            f"\nВ базе для точки только {selection.region_species_count} видов, "
            f"регион не заполнен. Дополнить — /contribute."
        )

    legend = []
    if any(s.habitat_mismatch for s in selection.all_scored):
        legend.append("~ — нетипичный биотоп, скор занижен вчетверо")
    if any(s.unconfirmed_nearby for s in selection.all_scored):
        legend.append("* — нет подтверждённых находок рядом по GBIF")
    if legend:
        lines.append("\n" + "\n".join(f"<i>{item}</i>" for item in legend))

    await message.answer("\n".join(lines))
