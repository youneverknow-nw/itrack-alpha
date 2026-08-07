"""Мастер настройки точки: город → точное место → итог.

Раньше входов было три (булавка, /place город, /place адрес), и все они
делали одно и то же вперемешку. Здесь один линейный путь с явными шагами.

Зачем вообще спрашивать город, если нужна точка: город сужает поиск улицы.
«Тверская» есть в десятке городов, и без города Nominatim выберет не тот.
Булавка города не требует — она уже точная, и мастер её пропускает.
"""

from __future__ import annotations

import html
import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

from bot.db.queries import Database
from bot.handlers.habitat import mix_line
from bot.services.brief import HABITAT_LABELS
from bot.services.species import HABITATS
from bot.services.alerts import AlertService
from bot.services.forecast import Forecaster
from bot.services.geocode import GeocodeClient, NominatimClient, Place
from bot.services.http import ServiceUnavailable
from bot.services.landcover import LandcoverClient

log = logging.getLogger(__name__)

router = Router(name="setup")


class Setup(StatesGroup):
    city = State()
    spot = State()
    habitat = State()


STEP1 = (
    "<b>Шаг 1 из 3. Город</b>\n"
    "Напиши город или район — например <code>Москва</code>.\n\n"
    "Он нужен, чтобы на следующем шаге найти твою улицу именно там: "
    "«Тверская» есть в десятке городов."
)

STEP3 = (
    "<b>Шаг 3 из 3. Что вокруг тебя</b>\n"
    "Это решает, каких видов ждать: степной вид в центре города не появится, "
    "лесной на асфальте тоже."
)

STEP2 = (
    "<b>Шаг 2 из 3. Точное место</b>\n"
    "Город даёт виды региона, точка — то, что растёт вокруг тебя. "
    "Между Тверской и Лосиным Островом виды разные, хотя город один.\n\n"
    "Пришли булавку кнопкой ниже или напиши улицу и дом — "
    "например <code>Тверская 5</code>."
)

PIN_KEYBOARD = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="Отправить булавку", request_location=True)]],
    resize_keyboard=True,
    one_time_keyboard=True,
)

SKIP_KEYBOARD = InlineKeyboardMarkup(
    inline_keyboard=[[InlineKeyboardButton(text="Пропустить — центр города", callback_data="setup:skip")]]
)

NOT_FOUND = "Ничего не нашёл. Попробуй другое написание."

# Варианты геокодера между показом кнопок и нажатием. В callback_data
# 64 байта — координаты с названием туда не влезают.
_CITIES: dict[int, list[Place]] = {}


# --------------------------------------------------------------------------- #
# Шаг 1: город
# --------------------------------------------------------------------------- #


async def start_setup(message: Message, state: FSMContext) -> None:
    await state.set_state(Setup.city)
    await message.answer(STEP1, reply_markup=ReplyKeyboardRemove())


READY_WORDS = {"готов", "готова", "готовы"}


@router.message(Setup.city, F.text & ~F.text.startswith("/"))
async def got_city(message: Message, state: FSMContext, geocoder: GeocodeClient) -> None:
    if message.text.strip().lower() in READY_WORDS:
        # Иначе «готов» уехал бы в геокодер и вернулся как «ничего не нашёл».
        await message.answer("Сначала закончим настройку. " + STEP1)
        return

    try:
        places = await geocoder.search(message.text)
    except ServiceUnavailable as exc:
        await message.answer(exc.user_message)
        return

    if not places:
        await message.answer(NOT_FOUND)
        return

    _CITIES[message.from_user.id] = places
    await message.answer(
        "Какой из них?",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=p.label, callback_data=f"setup:city:{i}")]
                for i, p in enumerate(places)
            ]
        ),
    )


@router.callback_query(F.data.startswith("setup:city:"))
async def chose_city(callback: CallbackQuery, state: FSMContext) -> None:
    places = _CITIES.get(callback.from_user.id) or []
    index = int(callback.data.rsplit(":", 1)[1])
    if index >= len(places):
        await callback.answer("Список устарел, начни заново: /start", show_alert=True)
        return

    city = places[index]
    await state.update_data(
        city_name=city.label,
        lat=city.lat,
        lon=city.lon,
        country_code=city.country_code,
        timezone=city.timezone,
    )
    await state.set_state(Setup.spot)

    await callback.message.edit_text(f"Город: <b>{html.escape(city.label)}</b>")
    await callback.answer()
    await callback.message.answer(STEP2, reply_markup=PIN_KEYBOARD)
    await callback.message.answer("Или считать по центру города:", reply_markup=SKIP_KEYBOARD)


# --------------------------------------------------------------------------- #
# Шаг 2: точное место
# --------------------------------------------------------------------------- #


@router.message(Setup.spot, F.location)
async def spot_by_pin(
    message: Message,
    state: FSMContext,
    db: Database,
    alerts: AlertService,
    forecaster: Forecaster,
    landcover: LandcoverClient,
) -> None:
    data = await state.get_data()
    place = Place(
        name=data.get("city_name") or "точка",
        lat=message.location.latitude,
        lon=message.location.longitude,
        country_code=data.get("country_code", ""),
        timezone=data.get("timezone", ""),
    )
    await finish_point(message, state, db, alerts, forecaster, landcover, place)


@router.message(Setup.spot, F.text & ~F.text.startswith("/"))
async def spot_by_street(
    message: Message,
    state: FSMContext,
    db: Database,
    alerts: AlertService,
    forecaster: Forecaster,
    landcover: LandcoverClient,
    addresses: NominatimClient,
) -> None:
    data = await state.get_data()
    city = data.get("city_name", "")

    # Город приклеивается к запросу — ровно ради этого он и спрашивался
    # на первом шаге. Иначе «Тверская 5» уедет в чужой город.
    query = f"{message.text}, {city}" if city else message.text
    try:
        places = await addresses.search(query)
    except ServiceUnavailable as exc:
        await message.answer(exc.user_message)
        return

    if not places:
        await message.answer(
            f"{NOT_FOUND}\nИли пришли булавку — так точнее всего.",
            reply_markup=PIN_KEYBOARD,
        )
        return

    await finish_point(message, state, db, alerts, forecaster, landcover, places[0])


@router.callback_query(Setup.spot, F.data == "setup:skip")
async def spot_by_city_center(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    alerts: AlertService,
    forecaster: Forecaster,
    landcover: LandcoverClient,
) -> None:
    data = await state.get_data()
    if "lat" not in data:
        await callback.answer("Начни заново: /start", show_alert=True)
        return

    place = Place(
        name=data["city_name"],
        lat=data["lat"],
        lon=data["lon"],
        country_code=data.get("country_code", ""),
        timezone=data.get("timezone", ""),
    )
    await callback.message.edit_text("Считаю по центру города.")
    await callback.answer()
    await finish_point(callback.message, state, db, alerts, forecaster, landcover, place)


# --------------------------------------------------------------------------- #
# Булавка вне мастера
# --------------------------------------------------------------------------- #


@router.message(F.location)
async def pin_anytime(
    message: Message,
    state: FSMContext,
    db: Database,
    alerts: AlertService,
    forecaster: Forecaster,
    landcover: LandcoverClient,
) -> None:
    """Булавка в любой момент — это сразу готовая точка.

    Спрашивать после неё город бессмысленно: координаты уже точные,
    а страна и таймзона приедут вместе с прогнозом.
    """
    place = Place(
        name=f"{message.location.latitude:.3f}, {message.location.longitude:.3f}",
        lat=message.location.latitude,
        lon=message.location.longitude,
    )
    await finish_point(message, state, db, alerts, forecaster, landcover, place)


# --------------------------------------------------------------------------- #
# Шаг 3: итог
# --------------------------------------------------------------------------- #


def habitat_keyboard(suggested: str | None) -> InlineKeyboardMarkup:
    """Семь кнопок биотопа. Подсказка карты, если она есть, идёт первой
    и помечена — но это подсказка, а не выбор за человека."""
    rows = []
    if suggested:
        rows.append([InlineKeyboardButton(
            text=f"✓ {HABITAT_LABELS[suggested]} — похоже на это",
            callback_data=f"hab:{suggested}",
        )])
    rows += [
        [InlineKeyboardButton(text=HABITAT_LABELS[h], callback_data=f"hab:{h}")]
        for h in HABITATS
        if h != suggested
    ]
    rows.append([InlineKeyboardButton(text="Не учитывать биотоп", callback_data="hab:unknown")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def finish_point(
    message: Message,
    state: FSMContext,
    db: Database,
    alerts: AlertService,
    forecaster: Forecaster,
    landcover: LandcoverClient,
    place: Place,
) -> None:
    await state.clear()
    tg_id = message.chat.id

    await db.set_location(
        tg_id, place.lat, place.lon, place.label, place.country_code, place.timezone or None
    )
    await message.answer(
        f"Точка: {html.escape(place.label)}",
        reply_markup=ReplyKeyboardRemove(),
    )

    # Карта — подсказка, а не источник правды. Публичный Overpass лежит,
    # режет по лимитам и врёт пустотой; строить на нём обязательный шаг
    # значит регулярно упираться в «не разобрал». Спрашиваем человека,
    # а карта в лучшем случае подсвечивает одну кнопку из семи.
    result = await landcover.look_around(place.lat, place.lon)
    hint = mix_line(result)
    await message.answer(
        f"{STEP3}\n\n{hint}" if hint else STEP3,
        reply_markup=habitat_keyboard(result.habitat),
    )

    user = await db.get_user(tg_id)
    alerts.schedule_daily(user)

    # Сводка уйдёт после выбора биотопа — он последний шаг, и считать
    # дважды незачем. Таймзону для рассылки заберём оттуда же.
