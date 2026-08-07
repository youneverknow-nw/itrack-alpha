"""Тесты фактора «водоём рядом» и цветных флагов.

Сам поиск воды живёт в test_landcover.py: он делается тем же запросом
к Overpass, что и биотоп.
"""

from __future__ import annotations

import pytest

from bot.services.brief import (
    FLAG_GREEN_FROM,
    FLAG_YELLOW_FROM,
    build_brief,
    score_flag,
)
from bot.services.scoring import WeatherSeries
from bot.services.species import WATER_BONUS, SpeciesCatalog, select_for_point
from tests.fixtures import HourSpec, open_meteo_payload

MOSCOW = (55.75, 37.62)
TODAY = "2026-07-16"

FLIGHT_WEEK = [
    HourSpec(temp=19, dew=13, wind=4.0, soil=0.20, pressure=1018),
    HourSpec(temp=22, dew=17, wind=3.0, soil=0.24, pressure=1014),
    HourSpec(temp=24, dew=21, wind=2.0, soil=0.28, pressure=1010),
    HourSpec(temp=17, dew=11, wind=5.0, soil=0.20, pressure=1012),
    HourSpec(temp=16, dew=10, wind=5.5, soil=0.18, pressure=1016),
]


@pytest.fixture(scope="module")
def catalog() -> SpeciesCatalog:
    return SpeciesCatalog()


@pytest.fixture(scope="module")
def weather() -> WeatherSeries:
    hours = [h for day in FLIGHT_WEEK for h in [day] * 24]
    return WeatherSeries.from_open_meteo(
        open_meteo_payload(hours, start="2026-07-14T00:00", sunset="21:15")
    )


# --------------------------------------------------------------------------- #
# Влияние на скор
# --------------------------------------------------------------------------- #


def test_water_raises_the_score_slightly(catalog, weather):
    def leader(water: bool):
        selection = select_for_point(
            catalog,
            weather,
            lat=MOSCOW[0],
            lon=MOSCOW[1],
            since_date=TODAY,
            water_nearby=water,
        )
        return next(s for s in selection.all_scored if s.species.id == "lasius_niger")

    dry, wet = leader(False), leader(True)

    assert wet.score > dry.score
    assert wet.score == pytest.approx(min(100, dry.score * WATER_BONUS), abs=1)
    # «Не сильный фактор»: прибавка меньше десятой части.
    assert wet.score - dry.score <= dry.score * 0.1


def test_water_bonus_never_pushes_past_a_hundred(catalog, weather):
    selection = select_for_point(
        catalog, weather, lat=MOSCOW[0], lon=MOSCOW[1], since_date=TODAY, water_nearby=True
    )

    assert all(s.score <= 100 for s in selection.all_scored)


def test_water_note_explains_it_is_about_collecting(catalog, weather):
    """Главная польза воды — не проценты, а то, что маток там прибивает
    к берегу и их видно."""
    selection = select_for_point(
        catalog, weather, lat=MOSCOW[0], lon=MOSCOW[1], since_date=TODAY, water_nearby=True
    )
    text = build_brief("Москва", weather, selection, f"{TODAY}T08:00")

    assert selection.water_nearby
    assert "В 500 м есть вода" in text
    assert "урез" in text


def test_no_water_no_note(catalog, weather):
    selection = select_for_point(
        catalog, weather, lat=MOSCOW[0], lon=MOSCOW[1], since_date=TODAY, water_nearby=False
    )
    text = build_brief("Москва", weather, selection, f"{TODAY}T08:00")

    assert "есть вода" not in text


# --------------------------------------------------------------------------- #
# Цветные флаги
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "score, flag",
    [
        (100, "🟢"), (95, "🟢"), (90, "🟢"),
        (89, "🟡"), (75, "🟡"), (70, "🟡"),
        (69, "🔴"), (30, "🔴"), (0, "🔴"),
    ],
)
def test_flag_thresholds(score, flag):
    assert score_flag(score) == flag


def test_flag_boundaries_match_the_constants():
    assert score_flag(FLAG_GREEN_FROM) == "🟢"
    assert score_flag(FLAG_GREEN_FROM - 1) == "🟡"
    assert score_flag(FLAG_YELLOW_FROM) == "🟡"
    assert score_flag(FLAG_YELLOW_FROM - 1) == "🔴"


def test_every_percentage_in_the_brief_carries_a_flag(catalog, weather):
    selection = select_for_point(
        catalog, weather, lat=MOSCOW[0], lon=MOSCOW[1], since_date=TODAY
    )
    text = build_brief("Москва", weather, selection, f"{TODAY}T08:00")

    for scored in selection.scored:
        assert f"{scored.score}% {score_flag(scored.score)}" in text
