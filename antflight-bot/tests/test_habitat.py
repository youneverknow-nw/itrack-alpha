"""Тесты биотопа: присутствие вида зависит не только от края и сезона."""

from __future__ import annotations

import textwrap

import pytest
import pytest_asyncio

from bot.db.queries import Database
from bot.services.brief import HABITAT_LABELS, build_brief
from bot.services.scoring import WeatherSeries
from bot.services.species import (
    HABITAT_MISMATCH_FACTOR,
    HABITATS,
    Species,
    SpeciesCatalog,
    SpeciesDataError,
    select_for_point,
)
from tests.fixtures import HourSpec, open_meteo_payload

MOSCOW = (55.75, 37.62)
TODAY = "2026-07-16"

FLIGHT_WEEK = [
    HourSpec(temp=19, dew=13, wind=4.0, soil=0.20, pressure=1018),
    HourSpec(temp=22, dew=17, wind=3.0, soil=0.24, pressure=1014),
    HourSpec(temp=26, dew=23, wind=1.5, soil=0.30, pressure=1006),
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


def pick(catalog, weather, habitat, species_id):
    selection = select_for_point(
        catalog, weather, lat=MOSCOW[0], lon=MOSCOW[1], since_date=TODAY, habitat=habitat
    )
    return next(s for s in selection.all_scored if s.species.id == species_id)


# --------------------------------------------------------------------------- #
# Главный сценарий
# --------------------------------------------------------------------------- #


def test_steppe_species_is_unlikely_in_the_city(catalog, weather):
    """Тот самый случай: Solenopsis fugax — луговой и степной вид,
    в плотной застройке его нет, какая бы ни стояла погода."""
    open_ground = pick(catalog, weather, "meadow", "solenopsis_fugax")
    downtown = pick(catalog, weather, "city", "solenopsis_fugax")

    assert open_ground.score > 70
    assert downtown.score == pytest.approx(open_ground.score * HABITAT_MISMATCH_FACTOR, abs=1)
    assert downtown.habitat_mismatch
    assert not open_ground.habitat_mismatch


def test_city_species_is_unaffected_downtown(catalog, weather):
    """Tetramorium живёт в щелях тротуарной плитки — его штрафовать не за что."""
    downtown = pick(catalog, weather, "city", "tetramorium_caespitum")

    assert not downtown.habitat_mismatch
    assert downtown.score > 70


def test_habitat_changes_who_leads_the_brief(catalog, weather):
    def leaders(habitat):
        selection = select_for_point(
            catalog, weather, lat=MOSCOW[0], lon=MOSCOW[1], since_date=TODAY, habitat=habitat
        )
        return {s.species.id for s in selection.dominant}

    assert leaders("city") != leaders("forest")
    assert leaders("forest") != leaders("meadow")


def test_forest_species_lead_in_the_forest(catalog, weather):
    selection = select_for_point(
        catalog, weather, lat=MOSCOW[0], lon=MOSCOW[1], since_date=TODAY, habitat="forest"
    )
    for scored in selection.dominant:
        assert "forest" in scored.species.habitats, scored.species.id


# --------------------------------------------------------------------------- #
# Отсутствие данных не штрафуется
# --------------------------------------------------------------------------- #


def test_unset_habitat_penalises_nobody(catalog, weather):
    """Молчание пользователя — не повод занижать всё подряд."""
    selection = select_for_point(
        catalog, weather, lat=MOSCOW[0], lon=MOSCOW[1], since_date=TODAY, habitat=None
    )

    assert not any(s.habitat_mismatch for s in selection.all_scored)


def test_untagged_species_is_never_mismatched():
    """Вид без habitats — не размечен, а не «нигде не живёт»."""
    species = Species(
        id="x",
        name_ru="Тест",
        name_sci="Testus testus",
        status="dominant",
        regions=(),
        months=frozenset(),
        founding="claustral",
        note="",
        tactics="",
    )

    assert species.habitats == frozenset()
    for habitat in HABITATS:
        assert species.suits_habitat(habitat)
        assert species.habitat_factor(habitat) == 1.0


def test_every_species_in_the_catalog_is_tagged(catalog):
    """Разметка биотопов должна покрывать базу целиком, иначе множитель
    молча перестаёт работать на новых видах."""
    for species in catalog.all:
        assert species.habitats, species.id


def test_every_habitat_key_has_a_russian_label():
    assert set(HABITATS) == set(HABITAT_LABELS)


def test_unknown_habitat_in_yaml_fails_loudly(tmp_path):
    path = tmp_path / "species.yaml"
    path.write_text(
        textwrap.dedent(
            """
            - id: test_ant
              name_ru: Тест
              name_sci: Formica testa
              status: dominant
              habitats: [city, космос]
              regions:
                - bbox: [50.0, 30.0, 60.0, 45.0]
              months: [7]
              peak_months: [7]
              anchor: sunset
              win_start_min: -90
              win_end_min: 60
              temp_min: 20
              temp_opt: [24, 29]
              temp_max: 35
              temp_floor: 13
              vpd_max: 0.9
              vpd_ceiling: 1.6
              soil_moisture_min: 0.18
              rain_prev_mm: 2.5
              wind_max: 5
              wind_ceiling: 6.3
              founding: claustral
              note: тест
              tactics: тест
            """
        ),
        encoding="utf-8",
    )

    with pytest.raises(SpeciesDataError, match="биотоп"):
        SpeciesCatalog(path).all


# --------------------------------------------------------------------------- #
# Текст сводки
# --------------------------------------------------------------------------- #


def test_mismatch_is_explained_in_the_brief(catalog, weather):
    selection = select_for_point(
        catalog, weather, lat=MOSCOW[0], lon=MOSCOW[1], since_date=TODAY, habitat="city"
    )
    text = build_brief("Москва", weather, selection, f"{TODAY}T08:00")

    if any(s.habitat_mismatch for s in selection.scored):
        assert "Нетипичный биотоп" in text
    else:  # в городской выдаче все виды подошли — тоже допустимый исход
        assert "Нетипичный биотоп" not in text


# --------------------------------------------------------------------------- #
# Хранение
# --------------------------------------------------------------------------- #


@pytest_asyncio.fixture
async def db(tmp_path):
    async with Database(tmp_path / "habitat.db") as database:
        yield database


async def test_habitat_round_trip(db):
    await db.set_habitat(4242, "forest")
    assert (await db.get_user(4242)).habitat == "forest"

    await db.set_habitat(4242, None)
    assert (await db.get_user(4242)).habitat is None


async def test_migration_adds_the_column_to_an_old_database(tmp_path):
    """У того, кто поднял бота до этой правки, таблица users старая.
    CREATE TABLE IF NOT EXISTS её не тронет — колонку доливает миграция.
    """
    import aiosqlite

    path = tmp_path / "old.db"
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """CREATE TABLE users (
                 tg_id INTEGER PRIMARY KEY, lat REAL, lon REAL, place_name TEXT,
                 country_code TEXT, timezone TEXT, daily_enabled INTEGER NOT NULL DEFAULT 0,
                 daily_time TEXT NOT NULL DEFAULT '08:00',
                 alerts_enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL)"""
        )
        await conn.execute(
            "INSERT INTO users (tg_id, place_name, created_at) VALUES (1, 'Москва', '2026-07-01')"
        )
        await conn.commit()

    async with Database(path) as db:
        user = await db.get_user(1)
        assert user.place_name == "Москва"   # старые данные на месте
        assert user.habitat is None          # новая колонка появилась

        await db.set_habitat(1, "meadow")
        assert (await db.get_user(1)).habitat == "meadow"


# --------------------------------------------------------------------------- #
# /species показывает всё, включая занижённое
# --------------------------------------------------------------------------- #


def test_mismatched_species_survives_in_the_full_list(catalog, weather):
    """Урезанный вид не исчезает: /species показывает и то, что ниже порога,
    иначе решение «вряд ли» невозможно перепроверить."""
    selection = select_for_point(
        catalog, weather, lat=MOSCOW[0], lon=MOSCOW[1], since_date=TODAY, habitat="city"
    )
    ids = {s.species.id for s in selection.all_scored}

    assert "solenopsis_fugax" in ids
    mismatched = [s for s in selection.all_scored if s.habitat_mismatch]
    assert mismatched, "в городе часть видов обязана оказаться нетипичной"
    assert all(s.score > 0 for s in mismatched), "занижаем, но не обнуляем"


def test_mismatch_sinks_below_a_suitable_species(catalog, weather):
    selection = select_for_point(
        catalog, weather, lat=MOSCOW[0], lon=MOSCOW[1], since_date=TODAY, habitat="city"
    )
    suitable = [s for s in selection.all_scored if not s.habitat_mismatch]
    mismatched = [s for s in selection.all_scored if s.habitat_mismatch]

    assert suitable and mismatched
    assert min(s.score for s in suitable) > max(s.score for s in mismatched)
