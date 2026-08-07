"""Тесты слоя БД. Каждый тест на своём файле — общего состояния между ними нет."""

from __future__ import annotations

import datetime as dt

import pytest
import pytest_asyncio

from bot.db.queries import (
    SOURCE_LOG,
    SOURCE_SCORE,
    Database,
    gbif_cell_key,
    loc_key,
)

TG = 424242
MOSCOW = (55.75, 37.62)


@pytest_asyncio.fixture
async def db(tmp_path):
    async with Database(tmp_path / "test.db") as database:
        yield database


# --------------------------------------------------------------------------- #
# Пользователи
# --------------------------------------------------------------------------- #


async def test_ensure_user_is_idempotent(db):
    first = await db.ensure_user(TG)
    second = await db.ensure_user(TG)

    assert first.tg_id == second.tg_id
    assert first.created_at == second.created_at  # повторный вызов не перезаписал
    assert not first.has_location
    assert first.alerts_enabled is True  # алерты по умолчанию включены
    assert first.daily_enabled is False


async def test_unknown_user_is_none(db):
    assert await db.get_user(999) is None


async def test_set_location_creates_user_if_needed(db):
    await db.set_location(TG, *MOSCOW, "Москва", "RU", "Europe/Moscow")
    user = await db.get_user(TG)

    assert user.has_location
    assert user.place_name == "Москва"
    assert user.country_code == "RU"
    assert user.loc_key == loc_key(*MOSCOW)


async def test_loc_key_raises_without_location(db):
    user = await db.ensure_user(TG)
    with pytest.raises(ValueError, match="не задана точка"):
        _ = user.loc_key


async def test_loc_key_groups_nearby_keepers():
    """0.1° ≈ 11 км: два кипера одного города делят рефрактерный период."""
    assert loc_key(55.751, 37.618) == loc_key(55.754, 37.622)
    assert loc_key(55.75, 37.62) != loc_key(56.20, 37.62)


async def test_subscriber_lists_require_a_location(db):
    await db.set_daily(TG, True, "07:30")
    assert await db.daily_subscribers() == []  # точки нет — рассылать некуда

    await db.set_location(TG, *MOSCOW, "Москва")
    subscribers = await db.daily_subscribers()

    assert [u.tg_id for u in subscribers] == [TG]
    assert subscribers[0].daily_time == "07:30"


async def test_alerts_can_be_turned_off(db):
    await db.set_location(TG, *MOSCOW, "Москва")
    assert [u.tg_id for u in await db.alert_subscribers()] == [TG]

    await db.set_alerts(TG, False)
    assert await db.alert_subscribers() == []


async def test_set_daily_without_time_keeps_previous(db):
    await db.set_daily(TG, True, "09:15")
    await db.set_daily(TG, False)
    user = await db.get_user(TG)

    assert user.daily_enabled is False
    assert user.daily_time == "09:15"


# --------------------------------------------------------------------------- #
# Правки порогов
# --------------------------------------------------------------------------- #


async def test_overrides_round_trip_and_upsert(db):
    await db.set_override(TG, "lasius_niger", "temp_min", 19.0)
    await db.set_override(TG, "lasius_niger", "temp_min", 18.0)  # повторная правка
    await db.set_override(TG, "lasius_niger", "wind_max", 6.0)

    assert await db.overrides_for(TG, "lasius_niger") == {"temp_min": 18.0, "wind_max": 6.0}


async def test_all_overrides_groups_by_species(db):
    await db.set_override(TG, "lasius_niger", "temp_min", 18.0)
    await db.set_override(TG, "myrmica_rubra", "wind_max", 3.0)

    assert await db.all_overrides(TG) == {
        "lasius_niger": {"temp_min": 18.0},
        "myrmica_rubra": {"wind_max": 3.0},
    }


async def test_clear_overrides_touches_one_species_only(db):
    await db.set_override(TG, "lasius_niger", "temp_min", 18.0)
    await db.set_override(TG, "myrmica_rubra", "wind_max", 3.0)

    await db.clear_overrides(TG, "lasius_niger")

    assert await db.overrides_for(TG, "lasius_niger") == {}
    assert await db.overrides_for(TG, "myrmica_rubra") == {"wind_max": 3.0}


# --------------------------------------------------------------------------- #
# Антидребезг
# --------------------------------------------------------------------------- #


async def test_alert_is_marked_exactly_once(db):
    assert await db.mark_alert_sent(TG, "2026-07-16", "lasius_niger") is True
    assert await db.mark_alert_sent(TG, "2026-07-16", "lasius_niger") is False
    assert await db.alert_already_sent(TG, "2026-07-16", "lasius_niger")


async def test_alert_debounce_is_per_day_and_species(db):
    await db.mark_alert_sent(TG, "2026-07-16", "lasius_niger")

    assert await db.mark_alert_sent(TG, "2026-07-17", "lasius_niger") is True
    assert await db.mark_alert_sent(TG, "2026-07-16", "myrmica_rubra") is True


# --------------------------------------------------------------------------- #
# Рефрактерный период
# --------------------------------------------------------------------------- #


async def test_days_since_flight_counts_only_the_past(db):
    """Запись за сегодня появляется в тот же час, когда скор пересёк 72.
    Если её учитывать, она немедленно обнулит сама себя множителем 0.4."""
    await db.record_flight_event(*MOSCOW, "lasius_niger", "2026-07-16", SOURCE_SCORE)

    assert await db.days_since_flight(*MOSCOW, "lasius_niger", "2026-07-16") is None
    assert await db.days_since_flight(*MOSCOW, "lasius_niger", "2026-07-18") == 2


async def test_days_since_flight_is_none_without_records(db):
    assert await db.days_since_flight(*MOSCOW, "lasius_niger", "2026-07-16") is None


async def test_days_since_flight_takes_the_latest_event(db):
    await db.record_flight_event(*MOSCOW, "lasius_niger", "2026-07-01", SOURCE_SCORE)
    await db.record_flight_event(*MOSCOW, "lasius_niger", "2026-07-14", SOURCE_LOG)

    assert await db.days_since_flight(*MOSCOW, "lasius_niger", "2026-07-16") == 2


async def test_flight_event_from_log_overwrites_the_predicted_one(db):
    """Подтверждённая находка — сигнал сильнее прогноза, source обновляется."""
    await db.record_flight_event(*MOSCOW, "lasius_niger", "2026-07-16", SOURCE_SCORE)
    await db.record_flight_event(*MOSCOW, "lasius_niger", "2026-07-16", SOURCE_LOG)

    async with db.conn.execute("SELECT source FROM flight_events") as cur:
        rows = await cur.fetchall()

    assert len(rows) == 1
    assert rows[0]["source"] == SOURCE_LOG


async def test_flight_events_are_shared_across_nearby_points(db):
    """Второй кипер в 5 км от первого видит тот же рефрактерный период."""
    await db.record_flight_event(55.751, 37.618, "lasius_niger", "2026-07-14", SOURCE_LOG)

    assert await db.days_since_flight(55.754, 37.622, "lasius_niger", "2026-07-16") == 2


async def test_days_since_map_returns_every_species_at_once(db):
    await db.record_flight_event(*MOSCOW, "lasius_niger", "2026-07-14", SOURCE_LOG)
    await db.record_flight_event(*MOSCOW, "myrmica_rubra", "2026-07-10", SOURCE_SCORE)
    await db.record_flight_event(*MOSCOW, "lasius_flavus", "2026-07-16", SOURCE_SCORE)  # сегодня

    result = await db.days_since_map(*MOSCOW, "2026-07-16")

    assert result == {"lasius_niger": 2, "myrmica_rubra": 6}


# --------------------------------------------------------------------------- #
# Журнал
# --------------------------------------------------------------------------- #


async def test_observation_round_trip(db):
    await db.ensure_user(TG)
    row_id = await db.add_observation(
        tg_id=TG,
        species_id="lasius_niger",
        count=12,
        observed_at="2026-07-16T20:30",
        lat=MOSCOW[0],
        lon=MOSCOW[1],
        temp=26.0,
        vpd=0.55,
        soil_moisture=0.28,
        score=92,
        note="мокрый асфальт у подъезда",
    )
    rows = await db.observations(TG)

    assert row_id > 0
    assert len(rows) == 1
    assert rows[0].count == 12
    assert rows[0].species_label == "lasius_niger"
    assert rows[0].note == "мокрый асфальт у подъезда"


async def test_free_text_species_is_supported(db):
    """Вида может не быть в базе — журнал не должен из-за этого отказывать."""
    await db.add_observation(
        tg_id=TG, species_free="что-то мелкое жёлтое", count=3, observed_at="2026-07-16T21:00"
    )
    rows = await db.observations(TG)

    assert rows[0].species_id is None
    assert rows[0].species_label == "что-то мелкое жёлтое"


async def test_observations_are_newest_first_and_limited(db):
    for day in range(10, 15):
        await db.add_observation(tg_id=TG, count=1, observed_at=f"2026-07-{day}T20:00")

    rows = await db.observations(TG, limit=2)

    assert [r.observed_at for r in rows] == ["2026-07-14T20:00", "2026-07-13T20:00"]


async def test_observations_are_per_user(db):
    await db.add_observation(tg_id=TG, count=1, observed_at="2026-07-16T20:00")
    await db.add_observation(tg_id=999, count=1, observed_at="2026-07-16T20:00")

    assert len(await db.observations(TG)) == 1


# --------------------------------------------------------------------------- #
# Кэш GBIF
# --------------------------------------------------------------------------- #


async def test_gbif_cache_round_trip(db):
    await db.gbif_store_count(*MOSCOW, "lasius_niger", 1543)

    assert await db.gbif_cached_count(*MOSCOW, "lasius_niger") == 1543
    assert await db.gbif_cached_count(*MOSCOW, "myrmica_rubra") is None


async def test_gbif_cache_expires(db):
    await db.gbif_store_count(*MOSCOW, "lasius_niger", 1543)
    stale = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=31)).isoformat(timespec="seconds")
    await db.conn.execute("UPDATE gbif_cache SET checked_at = ?", (stale,))
    await db.conn.commit()

    assert await db.gbif_cached_count(*MOSCOW, "lasius_niger") is None


async def test_gbif_cell_is_coarser_than_weather_cache():
    """Ячейка ~110 км — ровно радиус запроса к GBIF, мельче дробить нет смысла."""
    assert gbif_cell_key(55.75, 37.62) == gbif_cell_key(56.10, 37.90)
    assert gbif_cell_key(55.75, 37.62) != gbif_cell_key(21.03, 105.85)


async def test_zero_count_is_cached_and_not_confused_with_a_miss(db):
    """Ноль находок — это результат, а не отсутствие ответа: без явной проверки
    на None ноль читался бы как «в кэше пусто» и бил бы по GBIF каждый раз."""
    await db.gbif_store_count(*MOSCOW, "odontomachus_rixosus", 0)

    assert await db.gbif_cached_count(*MOSCOW, "odontomachus_rixosus") == 0


# --------------------------------------------------------------------------- #
# Служебное
# --------------------------------------------------------------------------- #


async def test_schema_is_applied_twice_without_error(tmp_path):
    """Бот перезапускается — схема накатывается на каждом старте."""
    path = tmp_path / "twice.db"
    async with Database(path) as db:
        await db.set_location(TG, *MOSCOW, "Москва")
    async with Database(path) as db:
        assert (await db.get_user(TG)).place_name == "Москва"


async def test_using_database_before_connect_fails_loudly(tmp_path):
    with pytest.raises(RuntimeError, match="connect"):
        _ = Database(tmp_path / "x.db").conn
