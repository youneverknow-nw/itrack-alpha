"""Тесты текста сводки: каркас, тон, длина, разбор HTML."""

from __future__ import annotations

import re

import pytest

from bot.services.brief import (
    MAX_LENGTH,
    alert_text,
    build_brief,
    human_date,
    why_line,
)
from bot.services.scoring import WeatherSeries
from bot.services.species import SpeciesCatalog, select_for_point
from tests.fixtures import HourSpec, open_meteo_payload

MOSCOW = (55.75, 37.62)
NOW = "2026-07-16T08:00"

FLIGHT_WEEK = [
    HourSpec(temp=19, dew=13, wind=4.0, soil=0.20, pressure=1018),
    HourSpec(temp=22, dew=17, wind=3.0, soil=0.22, pressure=1014),
    HourSpec(temp=26, dew=23, wind=1.5, soil=0.30, pressure=1006),
    HourSpec(temp=16, dew=10, wind=5.5, soil=0.18, pressure=1012),
    HourSpec(temp=15, dew=9, wind=6.0, soil=0.16, pressure=1016),
]
COLD_WEEK = [HourSpec(temp=13, dew=8, wind=6.0, soil=0.09, pressure=1022)] * 5


@pytest.fixture(scope="module")
def catalog() -> SpeciesCatalog:
    return SpeciesCatalog()


def render_parts(catalog, days: list[HourSpec], *, lat=MOSCOW[0], lon=MOSCOW[1], now=NOW):
    hours = [h for day in days for h in [day] * 24]
    weather = WeatherSeries.from_open_meteo(
        open_meteo_payload(hours, start="2026-07-14T00:00", sunset="21:15")
    )
    selection = select_for_point(catalog, weather, lat=lat, lon=lon, since_date=now[:10])
    return weather, selection


def render(catalog, days: list[HourSpec], *, lat=MOSCOW[0], lon=MOSCOW[1], place="Москва", now=NOW):
    weather, selection = render_parts(catalog, days, lat=lat, lon=lon, now=now)
    return build_brief(place, weather, selection, now), selection


# --------------------------------------------------------------------------- #
# Каркас
# --------------------------------------------------------------------------- #


def test_brief_follows_the_template(catalog):
    text, _ = render(catalog, FLIGHT_WEEK)

    assert text.startswith("📍 <b>Москва</b> · 16 июля, чт 08:00")
    assert "<b>Синоптика.</b>" in text
    assert "<b>Вердикт:</b> ВЫХОДИ" in text
    assert "<b>Окна</b>" in text
    assert "<b>Доминантные</b>" in text
    assert "<b>Интересные</b>" in text


def test_percentages_come_from_the_score(catalog):
    text, selection = render(catalog, FLIGHT_WEEK)
    leader = selection.dominant[0]

    assert f"{leader.score}%" in text


def test_every_species_carries_its_latin_name(catalog):
    """Русские названия плавают между источниками и регионами,
    Lasius niger — один во всём мире. По латыни вид и ищется."""
    text, selection = render(catalog, FLIGHT_WEEK)

    for scored in selection.scored:
        assert f"<i>{scored.species.name_sci}</i>" in text
        assert f"<b>{scored.species.name_ru}</b> · <i>{scored.species.name_sci}</i>" in text


def test_latin_name_is_in_the_alert_too(catalog):
    weather, selection = render_parts(catalog, FLIGHT_WEEK)
    text = alert_text(weather, "Москва", selection.dominant[0])

    assert f"<i>{selection.dominant[0].species.name_sci}</i>" in text


def test_quiet_brief_names_the_species_in_latin(catalog):
    text, selection = render(catalog, COLD_WEEK)
    leader = max(selection.all_scored, key=lambda s: s.score)

    assert f"<i>{leader.species.name_sci}</i>" in text


def test_windows_name_the_species_they_belong_to(catalog):
    """У дневных видов окно по циферблату, у сумеречных — от заката.
    Безымянный блок «Окна» читался бы как общее время лёта."""
    text, selection = render(catalog, FLIGHT_WEEK)

    assert f"<b>Окна</b> · <i>{selection.dominant[0].species.name_sci}</i>" in text


def test_fits_telegram_message_limit(catalog):
    text, _ = render(catalog, FLIGHT_WEEK)
    assert len(text) <= MAX_LENGTH


def test_only_one_emoji_and_no_exclamations(catalog):
    """Тон из ТЗ: как кипер киперу, без восклицаний и без эмодзи,
    кроме одного маркера места."""
    text, _ = render(catalog, FLIGHT_WEEK)

    assert text.count("📍") == 1
    assert "!" not in text
    # Разрешены ровно два вида символов: маркер места и цветной флаг.
    # Диапазоны шире эмодзи-блока: дингбаты и знаки вроде "⚠" и "✳"
    # формально не emoji, но в тексте читаются ровно так же.
    rest = text.replace("📍", "")
    for flag in ("🟢", "🟡", "🔴"):
        rest = rest.replace(flag, "")
    assert not re.search(
        r"[\U0001F300-\U0001FAFF\u2190-\u21FF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]", rest
    )


def test_protected_species_warning_is_shown(catalog):
    """Охранный статус — это про «можно ли брать», и узнать надо до выезда."""
    june = [
        HourSpec(temp=19, dew=13, wind=4.0, soil=0.20, pressure=1018),
        HourSpec(temp=21, dew=17, wind=3.0, soil=0.24, pressure=1014),
        HourSpec(temp=24, dew=21, wind=2.0, soil=0.30, pressure=1006),
        HourSpec(temp=17, dew=11, wind=5.0, soil=0.20, pressure=1012),
        HourSpec(temp=16, dew=10, wind=5.5, soil=0.18, pressure=1016),
    ]
    hours = [h for day in june for h in [day] * 24]
    weather = WeatherSeries.from_open_meteo(
        open_meteo_payload(hours, start="2026-06-14T00:00", sunset="21:15")
    )
    selection = select_for_point(
        catalog, weather, lat=MOSCOW[0], lon=MOSCOW[1], since_date="2026-06-16"
    )
    text = build_brief("Москва", weather, selection, "2026-06-16T08:00")

    shown = [s for s in selection.scored if s.species.protected]
    assert shown, "в июньской подмосковной выдаче должен быть охраняемый вид"
    for scored in shown:
        assert "Охрана." in text
        assert "Красную книгу" in text or "Красные книги" in text


def test_html_tags_are_balanced(catalog):
    """Telegram отвергает сообщение с непарным тегом целиком."""
    text, _ = render(catalog, FLIGHT_WEEK)

    for tag in ("b", "i"):
        assert text.count(f"<{tag}>") == text.count(f"</{tag}>")


# --------------------------------------------------------------------------- #
# Когда тихо
# --------------------------------------------------------------------------- #


def test_quiet_brief_names_the_best_day_and_the_failing_factor(catalog):
    text, _ = render(catalog, COLD_WEEK)

    assert "<b>Вердикт:</b> ТИХО" in text
    assert "Всю неделю тихо" in text
    assert "не хватает тепла" in text


def test_quiet_brief_does_not_list_zeroes(catalog):
    """Четыре вида по 0% киперу ничего не говорят — это шум, а не сводка.

    Ноль в строке «лучшее, что есть» остаётся: это ответ на вопрос
    «а когда всё-таки», а не список.
    """
    text, selection = render(catalog, COLD_WEEK)
    names = [s.species.name_ru for s in selection.all_scored]

    assert "<b>Доминантные</b>" not in text
    assert "<b>Интересные</b>" not in text
    assert sum(name in text for name in names) == 1  # назван ровно один вид


def test_quiet_brief_is_shorter_than_a_flight_one(catalog):
    quiet, _ = render(catalog, COLD_WEEK)
    flight, _ = render(catalog, FLIGHT_WEEK)

    assert len(quiet) < len(flight)


# --------------------------------------------------------------------------- #
# Заметки
# --------------------------------------------------------------------------- #


def test_non_flying_species_get_a_note_instead_of_a_percentage(catalog):
    text, _ = render(catalog, FLIGHT_WEEK, lat=21.03, lon=105.85, place="Ханой")

    assert "лёта маток нет" in text
    assert "почкованием" in text
    assert "гамергейтом" in text


def test_thin_region_is_announced_with_contribute(catalog):
    text, selection = render(catalog, FLIGHT_WEEK, lat=64.15, lon=-21.94, place="Рейкьявик")

    assert selection.region_is_thin
    assert "регион не заполнен" in text
    assert "/contribute" in text


# --------------------------------------------------------------------------- #
# Причины
# --------------------------------------------------------------------------- #


def test_closing_window_is_spoken_out_loud(catalog):
    """urgency > 0.35 — самая ценная строка сводки: она отличает бота
    от градусника."""
    text, _ = render(catalog, FLIGHT_WEEK)

    assert "окно закрывается" in text


def test_patience_is_spoken_when_the_best_is_ahead(catalog):
    warming = [
        HourSpec(temp=17, dew=12, wind=3.0, soil=0.24, pressure=1012),
        HourSpec(temp=18, dew=13, wind=3.0, soil=0.24, pressure=1012),
        HourSpec(temp=21, dew=17, wind=2.5, soil=0.25, pressure=1010),
        HourSpec(temp=27, dew=23, wind=1.0, soil=0.28, pressure=1006),
        HourSpec(temp=27, dew=23, wind=1.0, soil=0.28, pressure=1006),
    ]
    _, selection = render(catalog, warming)
    hours = [d.best for d in selection.all_scored[0].days if d.best]

    assert any(h.patience > 0.35 for h in hours)


def test_why_line_covers_every_factor_key():
    """Если в scoring добавится множитель, а фразы к нему нет — тест упадёт
    раньше, чем пользователь увидит «условия не сходятся»."""
    from bot.services.scoring import FACTOR_KEYS
    from bot.services.brief import FACTOR_REASONS

    assert set(FACTOR_KEYS) == set(FACTOR_REASONS)


# --------------------------------------------------------------------------- #
# Мелочи формата
# --------------------------------------------------------------------------- #


def test_human_date_is_russian_without_locale():
    """setlocale в slim-образе молча отдаёт английский, поэтому месяцы свои."""
    assert human_date("2026-07-16") == "16 июля, чт"
    assert human_date("2026-01-01") == "1 января, чт"
    assert human_date("2026-12-31") == "31 декабря, чт"


def test_alert_is_short_and_actionable(catalog):
    weather, selection = render_parts(catalog, FLIGHT_WEEK)
    text = alert_text(weather, "Москва", selection.dominant[0])

    assert len(text) < 400
    assert "📍" in text
    assert f"{selection.dominant[0].score}%" in text
    for tag in ("b", "i"):
        assert text.count(f"<{tag}>") == text.count(f"</{tag}>")


# --------------------------------------------------------------------------- #
# Почему именно этот день
# --------------------------------------------------------------------------- #

RAINY_WEEK = [
    HourSpec(temp=19, dew=13, wind=4.0, soil=0.20, pressure=1018),
    HourSpec(temp=21, dew=17, wind=3.0, soil=0.24, pressure=1012, precip=0.4),
    HourSpec(temp=25, dew=22, wind=1.5, soil=0.31, pressure=1004),
    HourSpec(temp=17, dew=11, wind=5.0, soil=0.22, pressure=1010),
    HourSpec(temp=16, dew=10, wind=5.5, soil=0.19, pressure=1014),
]


def test_verdict_says_why_not_just_when(catalog):
    """«ВЫХОДИ 16 июля» без причины — это команда, а не аргумент."""
    text, _ = render(catalog, RAINY_WEEK)
    verdict = text.split("<b>Вердикт:</b>")[1].split("\n\n")[0]

    assert "ВЫХОДИ" in verdict
    assert len(verdict.strip().splitlines()) == 2  # дата и строка причины


def test_rain_before_the_flight_is_named_explicitly(catalog):
    """Дождь накануне — первое, чему кипер верит, и он должен быть назван
    словом, а не спрятан за «условия сходятся»."""
    text, _ = render(catalog, RAINY_WEEK)

    assert "рошёл дождь" in text  # в начале строки — с заглавной
    assert "мм за сутки" in text


def test_dry_but_good_day_names_other_reasons(catalog):
    """Без дождя причина всё равно должна быть конкретной."""
    text, _ = render(catalog, FLIGHT_WEEK)

    assert "условия сходятся" not in text  # заглушка не должна всплывать
    assert any(
        phrase in text
        for phrase in ("земля влажная", "давление падает", "тепло в часы лёта", "тихо")
    )


def test_reason_is_capped_at_three_items(catalog):
    """Строка причины должна читаться с одного взгляда, а не быть списком."""
    from bot.services.brief import why_go

    weather, selection = render_parts(catalog, RAINY_WEEK)
    reason = why_go(weather, selection.dominant[0].best)

    assert reason
    assert reason.count(",") <= 3  # запятая внутри «дождь, 5 мм» тоже считается


def test_alert_carries_the_reason(catalog):
    """В пуше причина нужнее всего: человек читает его на бегу."""
    weather, selection = render_parts(catalog, RAINY_WEEK)
    text = alert_text(weather, "Москва", selection.dominant[0])

    assert "рошёл дождь" in text


def test_quiet_day_still_explains_what_is_missing(catalog):
    """Обратная сторона: на плохом дне причина остаётся про нехватку."""
    text, _ = render(catalog, COLD_WEEK)

    assert "не хватает тепла" in text
