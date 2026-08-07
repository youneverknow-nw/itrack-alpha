"""/habitat — биотоп вокруг точки.

География и сезон отвечают на вопрос «водится ли вид в этом краю», биотоп —
«водится ли он конкретно здесь». Solenopsis fugax встречается по всей средней
полосе, но на Тверской его нет: это луговой и степной вид.

Определяется автоматически по OpenStreetMap вокруг присланной точки, но
последнее слово за человеком: он стоит на месте и видит больше, чем карта.
"""

from __future__ import annotations

import logging

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.db.queries import Database
from bot.services.brief import HABITAT_LABELS
from bot.services.forecast import Forecaster
from bot.services.http import ServiceUnavailable
from bot.services.landcover import AROUND_RADIUS_M, LandcoverClient, Surroundings
from bot.services.species import HABITATS

log = logging.getLogger(__name__)

router = Router(name="habitat")

UNKNOWN = "unknown"
AUTO = "auto"

PROMPT = (
    "Что вокруг точки? От этого зависит, каких видов там ждать: "
    "степной вид в центре города не появится, лесной — на асфальте тоже."
)


def keyboard() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="Определить по карте", callback_data=f"hab:{AUTO}")]]
    rows += [
        [InlineKeyboardButton(text=HABITAT_LABELS[h], callback_data=f"hab:{h}")]
        for h in HABITATS
    ]
    rows.append([InlineKeyboardButton(text="Не учитывать биотоп", callback_data=f"hab:{UNKNOWN}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def current_line(habitat: str | None, auto: bool) -> str:
    if not habitat:
        return "Биотоп не задан — считаю по всем видам региона."
    source = "по карте" if auto else "выбрано вручную"
    return f"Сейчас: <b>{HABITAT_LABELS[habitat]}</b> ({source})."


async def detect_and_save(
    db: Database, landcover: LandcoverClient, tg_id: int, lat: float, lon: float
) -> Surroundings:
    """Осматривает окрестности и сохраняет биотоп, только если уверен.

    Неуверенный вывод не применяется молча. Проверено вживую: на Ленинском
    проспекте подсчёт полигонов вокруг выдавал «опушку», а неверный биотоп
    режет скор вчетверо и искажает выдачу незаметно для человека.
    Догадка показывается кнопкой — одно нажатие дешевле, чем испорченная
    сводка, о которой не узнаешь.
    """
    result = await landcover.look_around(lat, lon)
    if result.habitat is not None and result.sure:
        await db.set_habitat(tg_id, result.habitat, auto=True)
    else:
        # Прежний биотоп относился к прежней точке — он больше не действителен.
        await db.set_habitat(tg_id, None, auto=False)
    return result


# Короткие слова для перечисления «что вокруг» — полные подписи там слишком
# длинные и строка перестаёт читаться.
MIX_WORDS = {
    "city": "застройка",
    "park": "парки и дачи",
    "meadow": "луга и поля",
    "forest": "лес",
    "forest_edge": "опушки",
    "wetland": "сырые места",
    "steppe": "сухие пустоши",
}


def mix_line(result: Surroundings) -> str:
    """Что нашлось вокруг — человеку показывается основание, а не только вывод."""
    parts = [MIX_WORDS[h] for h, _ in result.mix[:4] if h in MIX_WORDS]
    if result.buildings:
        parts.append(f"{result.buildings} зданий")
    if not parts:
        return ""
    return f"В радиусе {AROUND_RADIUS_M} м: {', '.join(parts)}."


def detected_line(result: Surroundings) -> str:
    mix = mix_line(result)

    if result.habitat is None:
        head = (
            "Что вокруг — по карте не разобрал: в OpenStreetMap эта точка "
            "не размечена либо сервер карт не ответил.\n"
            "Ничего не сломалось — просто считаю по всем видам региона. "
            "Скажи сам, и выдача станет точнее: /habitat"
        )
        return f"{mix}\n\n{head}" if mix else head

    label = HABITAT_LABELS[result.habitat]
    if result.sure:
        head = f"Ты внутри: <b>{label}</b> — по карте."
        tail = "Не так? Поправь: /habitat"
    else:
        head = (
            f"Похоже на: <b>{label}</b> — точного контура на карте нет, "
            f"вывод по окружению."
        )
        tail = "Пока не применяю. Подтверди или выбери своё:"

    lines = [line for line in (mix, head, tail) if line]
    return "\n".join(lines)


def confirm_keyboard(result: Surroundings) -> InlineKeyboardMarkup | None:
    """Клавиатура под неуверенной догадкой: предложенное первым, потом всё."""
    if result.habitat is None or result.sure:
        return None

    rows = [[InlineKeyboardButton(
        text=f"Да, {HABITAT_LABELS[result.habitat].lower()}",
        callback_data=f"hab:{result.habitat}",
    )]]
    rows += [
        [InlineKeyboardButton(text=HABITAT_LABELS[h], callback_data=f"hab:{h}")]
        for h in HABITATS
        if h != result.habitat
    ]
    rows.append([InlineKeyboardButton(text="Не учитывать биотоп", callback_data=f"hab:{UNKNOWN}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("habitat"))
async def cmd_habitat(message: Message, db: Database) -> None:
    user = await db.ensure_user(message.from_user.id)
    await message.answer(
        f"{current_line(user.habitat, user.habitat_auto)}\n\n{PROMPT}",
        reply_markup=keyboard(),
    )


@router.callback_query(lambda c: c.data and c.data.startswith("hab:"))
async def choose_habitat(
    callback: CallbackQuery,
    db: Database,
    landcover: LandcoverClient,
    forecaster: Forecaster,
) -> None:
    value = callback.data.split(":", 1)[1]

    if value == AUTO:
        user = await db.get_user(callback.from_user.id)
        if user is None or not user.has_location:
            await callback.answer("Сначала пришли точку", show_alert=True)
            return
        await callback.answer("Смотрю карту…")
        result = await detect_and_save(db, landcover, user.tg_id, user.lat, user.lon)
        await callback.message.edit_text(
            detected_line(result), reply_markup=confirm_keyboard(result)
        )
        return

    habitat = None if value == UNKNOWN else value
    if habitat is not None and habitat not in HABITATS:
        await callback.answer("Неизвестный биотоп", show_alert=True)
        return

    # auto=False: ручной выбор помечается как ручной, и следующий автодетект
    # по этой же точке его не перетрёт.
    await db.set_habitat(callback.from_user.id, habitat, auto=False)

    if habitat is None:
        text = "Биотоп сброшен — считаю по всем видам региона."
    else:
        text = f"Биотоп: <b>{HABITAT_LABELS[habitat]}</b>"
    await callback.message.edit_text(text)
    await callback.answer()

    # Выбор биотопа — последний шаг настройки, и после него человек ждёт
    # результат, а не приглашение написать ещё одну команду.
    user = await db.get_user(callback.from_user.id)
    if user is None or not user.has_location:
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
        await callback.message.answer(exc.user_message)
        return

    await callback.message.answer(forecast.text())
    await callback.message.answer(
        "Готово. Дальше: <code>готов</code> — свежая сводка, "
        "/species — все виды точки, /daily on 08:00 — утренняя рассылка."
    )
