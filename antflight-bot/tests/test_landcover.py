"""Тесты определения биотопа по OpenStreetMap вокруг точки."""

from __future__ import annotations

import httpx
import pytest
import pytest_asyncio

from bot.db.queries import Database
from bot.services.landcover import AROUND_RADIUS_M, LandcoverClient, classify

MOSCOW = (55.75, 37.62)


def tagged(*tags: dict) -> httpx.Response:
    return httpx.Response(200, json={"elements": [{"type": "way", "tags": t} for t in tags]})


class Recorder:
    def __init__(self, *responses: httpx.Response | Exception) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self.responses[min(len(self.requests) - 1, len(self.responses) - 1)]
        if isinstance(item, Exception):
            raise item
        return item

    @property
    def calls(self) -> int:
        return len(self.requests)


async def _no_sleep(_: float) -> None:
    return None


@pytest.fixture(autouse=True)
def reset_breaker():
    """Предохранитель Overpass — модульная глобаль (он и должен быть общим
    на всех пользователей). В тестах это течёт: один упавший запрос гасил
    сеть для всех следующих тестов."""
    from bot.services.overpass import breaker

    breaker.reset()
    yield
    breaker.reset()


@pytest_asyncio.fixture
async def db(tmp_path):
    async with Database(tmp_path / "landcover.db") as database:
        yield database


def client(recorder: Recorder, db: Database) -> LandcoverClient:
    return LandcoverClient(
        httpx.AsyncClient(transport=httpx.MockTransport(recorder)), db, sleep=_no_sleep
    )


# --------------------------------------------------------------------------- #
# Классификация
# --------------------------------------------------------------------------- #


def test_forest_is_recognised():
    assert classify([{"tags": {"landuse": "forest"}}]) == "forest"
    assert classify([{"tags": {"natural": "wood"}}]) == "forest"


def test_dense_housing_is_a_city():
    assert classify([{"tags": {"landuse": "residential"}}]) == "city"


def test_unmapped_downtown_is_recognised_by_buildings():
    """В центре Москвы OSM рисует дома, а не землепользование: is_in там
    пуст. Проверено вживую — на Тверской 15 зданий в 150 м."""
    buildings = {"type": "count", "tags": {"total": "15"}}
    assert classify([buildings]) == "city"


def test_a_couple_of_houses_is_not_a_city():
    """Деревня в поле городом не становится."""
    assert classify([{"type": "count", "tags": {"total": "3"}}]) is None


def test_park_beats_surrounding_housing():
    """Стоишь в парке посреди города — это парк, а не город."""
    assert classify([{"tags": {"leisure": "park"}}, {"tags": {"landuse": "residential"}}]) == "park"


# Полигон, найденный в радиусе вокруг: у него есть center.
def near(**tags) -> dict:
    return {"type": "way", "tags": tags, "center": {"lat": 1.0, "lon": 2.0}}


def test_open_ground_with_forest_nearby_is_an_edge():
    """Ради этого случая всё и затевалось: на границе леса и поля и ловят."""
    assert classify([near(landuse="meadow"), near(landuse="forest")]) == "forest_edge"
    assert classify([near(natural="scrub"), near(landuse="forest")]) == "forest_edge"


def test_park_with_trees_stays_a_park():
    """Парк Горького с рощами — это парк, а не опушка: там и виды парковые."""
    assert classify([near(leisure="park"), near(leisure="park"), near(landuse="forest")]) == "park"


def test_downtown_is_recognised_by_buildings_not_by_greenery():
    """Первая версия объявляла центр Москвы опушкой: хватало одной куртины
    деревьев рядом с кварталом. Застройка — сигнал сильнее и однозначнее."""
    elements = [near(landuse="residential"), near(landuse="forest"),
                {"type": "count", "tags": {"total": "15"}}]
    assert classify(elements) == "city"


def test_standing_inside_the_forest_is_forest_not_edge():
    """Полигон под ногами (без center) — точный ответ, он и побеждает."""
    assert classify([{"tags": {"landuse": "forest"}}, near(landuse="forest")]) == "forest"


def test_wetland_wins_over_everything():
    elements = [{"tags": {"natural": "wetland"}}, {"tags": {"landuse": "meadow"}}]
    assert classify(elements) == "wetland"


def test_dachas_count_as_park():
    assert classify([{"tags": {"landuse": "allotments"}}]) == "park"


def test_farmland_is_a_meadow():
    assert classify([{"tags": {"landuse": "farmland"}}]) == "meadow"


def test_scrub_and_sand_are_steppe():
    assert classify([{"tags": {"natural": "scrub"}}]) == "steppe"
    assert classify([{"tags": {"natural": "sand"}}]) == "steppe"


def test_nested_polygons_resolve_to_the_narrower_one():
    """is_in отдаёт вложенные полигоны разом: парк внутри жилого района
    приходит вместе с ним. Побеждает узкий — в парке ты в парке."""
    assert classify([{"tags": {"leisure": "park"}}, {"tags": {"landuse": "residential"}}]) == "park"
    assert classify([{"tags": {"landuse": "forest"}}, {"tags": {"landuse": "residential"}}]) == "forest"


def test_unmapped_area_returns_none():
    """None и «город» — разные ответы. Неверный биотоп режет скор вчетверо,
    поэтому лучше не фильтровать вовсе, чем фильтровать наугад."""
    assert classify([]) is None
    assert classify([{"tags": {"building": "yes"}}]) is None
    assert classify([{"tags": {}}]) is None


def test_empty_response_is_undetermined():
    """Пустой ответ — это «не знаю», а не «город». Неверный биотоп режет
    скор вчетверо, поэтому гадать на пустом месте нельзя."""
    assert classify([]) is None
    assert classify([{"type": "way"}, {"tags": None}]) is None
    assert classify([{"type": "count", "tags": {"total": "0"}}]) is None


# --------------------------------------------------------------------------- #
# Клиент
# --------------------------------------------------------------------------- #


async def test_detect_reads_and_caches(db):
    recorder = Recorder(tagged({"landuse": "forest"}))
    c = client(recorder, db)

    assert await c.detect(*MOSCOW) == "forest"
    assert await c.detect(*MOSCOW) == "forest"
    assert recorder.calls == 1


async def test_unmapped_result_is_cached_too(db):
    """Иначе бот бил бы по Overpass при каждой сводке в неразмеченной глуши."""
    recorder = Recorder(tagged({"building": "yes"}))
    c = client(recorder, db)

    assert await c.detect(*MOSCOW) is None
    assert await c.detect(*MOSCOW) is None
    assert recorder.calls == 1


async def test_query_asks_only_for_tags_we_can_read(db):
    """Запрос собирается из OSM_TO_HABITAT. Иначе он разъедется с разбором:
    добавишь тег в таблицу, а запрос его не спросит."""
    from bot.services.landcover import OSM_TO_HABITAT

    recorder = Recorder(tagged({"landuse": "forest"}))
    await client(recorder, db).detect(*MOSCOW)
    query = dict(httpx.URL(str(recorder.requests[0].url)).params)["data"]

    assert f"around:{AROUND_RADIUS_M}" in query
    for key, value in OSM_TO_HABITAT:
        assert value in query, f"{key}={value} не спрашивается"
    # Узлы не берём: сотни natural=tree в парке забивали лимит.
    assert "nwr(" not in query and "wr(around" in query


async def test_overpass_outage_leaves_habitat_undetermined(db):
    recorder = Recorder(httpx.ConnectError("boom"))
    c = client(recorder, db)

    assert await c.detect(*MOSCOW) is None
    assert await db.landcover_cached(*MOSCOW) is None  # неудачу не кэшируем


# --------------------------------------------------------------------------- #
# Ручной выбор против автоопределения
# --------------------------------------------------------------------------- #


async def test_manual_choice_is_marked_as_manual(db):
    await db.set_habitat(1, "forest", auto=False)
    user = await db.get_user(1)

    assert user.habitat == "forest"
    assert user.habitat_auto is False


async def test_auto_choice_is_marked_as_auto(db):
    await db.set_habitat(1, "park", auto=True)
    user = await db.get_user(1)

    assert user.habitat == "park"
    assert user.habitat_auto is True


async def test_habitat_auto_column_is_added_to_an_old_database(tmp_path):
    import aiosqlite

    path = tmp_path / "old.db"
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            """CREATE TABLE users (
                 tg_id INTEGER PRIMARY KEY, lat REAL, lon REAL, place_name TEXT,
                 country_code TEXT, timezone TEXT, habitat TEXT,
                 daily_enabled INTEGER NOT NULL DEFAULT 0,
                 daily_time TEXT NOT NULL DEFAULT '08:00',
                 alerts_enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL)"""
        )
        await conn.execute(
            "INSERT INTO users (tg_id, habitat, created_at) VALUES (1, 'forest', '2026-07-01')"
        )
        await conn.commit()

    async with Database(path) as db:
        user = await db.get_user(1)
        assert user.habitat == "forest"     # прежний выбор цел
        assert user.habitat_auto is False   # новая колонка со значением по умолчанию


# --------------------------------------------------------------------------- #
# Уверенность: догадка не применяется молча
# --------------------------------------------------------------------------- #

from bot.services.landcover import survey  # noqa: E402


def test_polygon_underfoot_gives_a_sure_answer():
    result = survey([{"tags": {"landuse": "forest"}}])

    assert result.habitat == "forest"
    assert result.sure is True


def test_guess_from_surroundings_is_marked_unsure():
    """Вживую на Ленинском проспекте подсчёт полигонов вокруг выдавал
    «опушку». Такой вывод обязан помечаться как догадка."""
    around = [{"tags": {"landuse": "meadow"}, "center": {"lat": 1, "lon": 2}}]
    result = survey(around)

    assert result.habitat == "meadow"
    assert result.sure is False


def test_mix_reports_what_is_around():
    """Человеку показывается основание, а не только вывод."""
    around = [
        {"tags": {"landuse": "forest"}, "center": {"lat": 1, "lon": 2}},
        {"tags": {"landuse": "forest"}, "center": {"lat": 1, "lon": 2}},
        {"tags": {"landuse": "residential"}, "center": {"lat": 1, "lon": 2}},
    ]
    result = survey(around)

    assert dict(result.mix) == {"forest": 2, "city": 1}


def test_inside_and_around_do_not_mix_up():
    """Полигон под ногами приходит без center, окрестный — с center.
    Перепутать их значит выдать догадку за точный ответ."""
    elements = [
        {"tags": {"leisure": "park"}},                                   # под ногами
        {"tags": {"landuse": "residential"}, "center": {"lat": 1, "lon": 2}},  # вокруг
    ]
    result = survey(elements)

    assert result.habitat == "park"
    assert result.sure is True
    assert dict(result.mix) == {"city": 1}


def test_buildings_alone_identify_a_city():
    """В центре Москвы OSM рисует дома, а не землепользование."""
    result = survey([{"type": "count", "tags": {"total": "18"}}])

    assert result.buildings == 18
    assert result.habitat == "city"
    assert result.sure is True


async def test_unsure_guess_is_not_saved(tmp_path):
    """Ключевое: неверный биотоп режет скор вчетверо незаметно для человека.
    Догадка должна дойти до него кнопкой, а не примениться сама."""
    from bot.handlers.habitat import confirm_keyboard, detect_and_save

    class Stub:
        def __init__(self, result):
            self.result = result

        async def look_around(self, lat, lon):
            return self.result

    async with Database(tmp_path / "unsure.db") as db:
        unsure = survey([{"tags": {"landuse": "meadow"}, "center": {"lat": 1, "lon": 2}}])
        result = await detect_and_save(db, Stub(unsure), 1, 55.75, 37.62)

        assert result.habitat == "meadow"
        assert (await db.get_user(1)).habitat is None      # не сохранён
        assert confirm_keyboard(result) is not None        # но предложен

        sure = survey([{"tags": {"landuse": "forest"}}])
        await detect_and_save(db, Stub(sure), 1, 55.75, 37.62)

        assert (await db.get_user(1)).habitat == "forest"  # уверенный — сохранён
        assert confirm_keyboard(sure) is None


# --------------------------------------------------------------------------- #
# Один запрос вместо двух: вода приходит вместе с биотопом
# --------------------------------------------------------------------------- #


def test_water_comes_from_the_same_query():
    """Раздельный поход за водой стоил ещё полминуты на мёртвых зеркалах —
    ровно из-за него бот и выглядел зависшим после геопозиции."""
    result = survey([
        {"tags": {"landuse": "forest"}},
        near(natural="water"),
        {"type": "count", "tags": {"total": "0"}},
    ])

    assert result.habitat == "forest"
    assert result.buildings == 0
    assert result.water_nearby is True


def test_no_water_tag_means_no_water():
    result = survey([near(landuse="forest"), {"type": "count", "tags": {"total": "0"}}])

    assert result.water_nearby is False


async def test_cache_returns_both_habitat_and_water(tmp_path):
    async with Database(tmp_path / "cache.db") as db:
        await db.landcover_store(55.75, 37.62, "forest", True)
        assert await db.landcover_cached(55.75, 37.62) == ("forest", True)

        await db.landcover_store(55.75, 37.62, "", False)
        assert await db.landcover_cached(55.75, 37.62) == ("", False)


async def test_second_look_does_not_hit_the_network(tmp_path):
    async with Database(tmp_path / "twice.db") as db:
        recorder = Recorder(httpx.Response(200, json={"elements": [
            {"type": "way", "tags": {"landuse": "forest"}},
            {"type": "way", "tags": {"natural": "water"},
             "center": {"lat": 1.0, "lon": 2.0}},
            {"type": "count", "tags": {"total": "0"}},
        ]}))
        c = client(recorder, db)

        first = await c.look_around(55.75, 37.62)
        second = await c.look_around(55.75, 37.62)

        assert first.habitat == second.habitat == "forest"
        assert first.water_nearby and second.water_nearby
        assert recorder.calls == 1


# --------------------------------------------------------------------------- #
# Предохранитель
# --------------------------------------------------------------------------- #


async def test_breaker_stops_hammering_dead_mirrors(tmp_path):
    """После полного отказа следующие вызовы возвращаются мгновенно.
    Без этого каждая команда снова тратила бы полминуты на те же трупы."""
    from bot.services.overpass import MIRRORS, breaker

    async with Database(tmp_path / "breaker.db") as db:
        recorder = Recorder(httpx.ConnectError("boom"))
        c = client(recorder, db)

        assert await c.detect(55.75, 37.62) is None
        first_round = recorder.calls
        assert first_round == len(MIRRORS)   # по одной попытке на зеркало
        assert breaker.is_open

        assert await c.detect(56.10, 38.00) is None
        assert recorder.calls == first_round   # сеть больше не трогали


async def test_breaker_resets_after_a_good_answer(tmp_path):
    from bot.services.overpass import breaker

    async with Database(tmp_path / "reset.db") as db:
        recorder = Recorder(
            httpx.ConnectError("boom"),
            httpx.Response(200, json={"elements": [{"type": "way", "tags": {"landuse": "forest"}}]}),
        )
        c = client(recorder, db)

        assert await c.detect(55.75, 37.62) == "forest"
        assert not breaker.is_open
