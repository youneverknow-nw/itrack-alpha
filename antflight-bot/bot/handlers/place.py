"""/place и /trip — быстрая смена точки для тех, кто уже освоился.

Мастер /start ведёт по шагам, эти команды делают то же самое одной строкой.
Итоговый путь общий — finish_point из setup.py, чтобы поведение двух входов
не разъезжалось.
"""

from __future__ import annotations

import html

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.db.queries import Database
from bot.handlers.habitat import detected_line
from bot.handlers.setup import finish_point
from bot.services.alerts import AlertService
from bot.services.forecast import Forecaster
from bot.services.geocode import GeocodeClient, NominatimClient, Place
from bot.services.http import ServiceUnavailable
from bot.services.landcover import LandcoverClient

router = Router(name="place")

USAGE = (
    "Укажи место: <code>/place Москва</code> или "
    "<code>/place Тверская 5, Москва</code>.\n"
    "Чем точнее адрес, тем точнее я посмотрю, что вокруг. "
    "Пошагово — /start."
)
NOT_FOUND = "Ничего не нашёл. Попробуй другое написание или пришли булавку."

# Варианты геокодера между показом кнопок и нажатием: в callback_data
# 64 байта, координаты с названием туда не влезают.
_PENDING: dict[tuple[int, str], list[Place]] = {}


async def _search(
    message: Message,
    command: CommandObject,
    geocoder: GeocodeClient,
    addresses: NominatimClient,
    mode: str,
) -> None:
    query = (command.args or "").strip()
    if not query:
        await message.answer(USAGE)
        return

    # Сначала быстрый геокодер Open-Meteo — он знает города. Не нашёл значит
    # запрос похож на адрес, и его разберёт Nominatim: улица и дом задают
    # точку с точностью до метров, а от неё зависит, что вокруг.
    try:
        places = await geocoder.search(query) or await addresses.search(query)
    except ServiceUnavailable as exc:
        await message.answer(exc.user_message)
        return

    if not places:
        await message.answer(NOT_FOUND)
        return

    _PENDING[(message.from_user.id, mode)] = places
    await message.answer(
        "Какое из них?",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=p.label, callback_data=f"{mode}:{i}")]
                for i, p in enumerate(places)
            ]
        ),
    )


@router.message(Command("place"))
async def cmd_place(
    message: Message,
    command: CommandObject,
    geocoder: GeocodeClient,
    addresses: NominatimClient,
) -> None:
    await _search(message, command, geocoder, addresses, "place")


@router.message(Command("trip"))
async def cmd_trip(
    message: Message,
    command: CommandObject,
    geocoder: GeocodeClient,
    addresses: NominatimClient,
) -> None:
    await _search(message, command, geocoder, addresses, "trip")


def _pick(tg_id: int, mode: str, index: int) -> Place | None:
    places = _PENDING.get((tg_id, mode)) or []
    return places[index] if index < len(places) else None


@router.callback_query(lambda c: c.data and c.data.startswith("place:"))
async def choose_home(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    forecaster: Forecaster,
    alerts: AlertService,
    landcover: LandcoverClient,
) -> None:
    place = _pick(callback.from_user.id, "place", int(callback.data.split(":")[1]))
    if place is None:
        await callback.answer("Список устарел, повтори /place", show_alert=True)
        return

    await callback.message.edit_text(f"Домашняя точка: {html.escape(place.label)}")
    await callback.answer()
    await finish_point(callback.message, state, db, alerts, forecaster, landcover, place)


@router.callback_query(lambda c: c.data and c.data.startswith("trip:"))
async def choose_trip(
    callback: CallbackQuery, forecaster: Forecaster, landcover: LandcoverClient
) -> None:
    """Разовая точка: считаем и показываем, домашнюю не трогаем."""
    place = _pick(callback.from_user.id, "trip", int(callback.data.split(":")[1]))
    if place is None:
        await callback.answer("Список устарел, повтори /trip", show_alert=True)
        return

    await callback.message.edit_text(f"Разово: {html.escape(place.label)}")
    await callback.answer()
    await callback.message.answer("Смотрю, что вокруг…")

    result = await landcover.look_around(place.lat, place.lon)
    await callback.message.answer(detected_line(result))

    try:
        forecast = await forecaster.for_point(
            place.lat,
            place.lon,
            place=place.label,
            country_code=place.country_code or None,
            tg_id=callback.from_user.id,
            habitat=result.habitat if result.sure else None,
        )
    except ServiceUnavailable as exc:
        await callback.message.answer(exc.user_message)
        return

    await callback.message.answer(forecast.text())
