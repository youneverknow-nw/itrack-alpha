"""Тесты геокодера и GBIF."""

from __future__ import annotations

import httpx
import pytest
import pytest_asyncio

from bot.db.queries import Database
from bot.services.gbif import GbifClient
from bot.services.geocode import GeocodeClient, Place
from bot.services.http import ServiceUnavailable
from bot.services.species import SpeciesCatalog

MOSCOW = (55.75, 37.62)

GEOCODE_RESULTS = {
    "results": [
        {
            "name": "Москва",
            "latitude": 55.75222,
            "longitude": 37.61556,
            "country": "Россия",
            "country_code": "ru",
            "admin1": "Москва",
            "timezone": "Europe/Moscow",
        },
        {
            "name": "Москва",
            "latitude": 56.9,
            "longitude": 43.5,
            "country": "Россия",
            "country_code": "ru",
            "admin1": "Нижегородская область",
            "timezone": "Europe/Moscow",
        },
    ]
}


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


def geocoder(recorder: Recorder) -> GeocodeClient:
    return GeocodeClient(
        httpx.AsyncClient(transport=httpx.MockTransport(recorder)), sleep=_no_sleep
    )


# --------------------------------------------------------------------------- #
# Геокодер
# --------------------------------------------------------------------------- #


async def test_search_parses_results():
    client = geocoder(Recorder(httpx.Response(200, json=GEOCODE_RESULTS)))

    places = await client.search("Москва")

    assert len(places) == 2
    assert places[0].lat == pytest.approx(55.75222)
    assert places[0].country_code == "RU"  # приведён к верхнему регистру
    assert places[0].timezone == "Europe/Moscow"


async def test_label_disambiguates_namesakes():
    """В выдаче почти всегда несколько тёзок — без региона выбрать нельзя."""
    client = geocoder(Recorder(httpx.Response(200, json=GEOCODE_RESULTS)))

    labels = [p.label for p in await client.search("Москва")]

    assert labels[0] != labels[1]
    assert "Нижегородская область" in labels[1]


async def test_label_does_not_repeat_the_city_name():
    place = Place(name="Москва", lat=1, lon=2, country="Россия", admin1="Москва")
    assert place.label == "Москва, Россия"


async def test_empty_query_does_not_touch_the_network():
    recorder = Recorder(httpx.Response(200, json=GEOCODE_RESULTS))
    client = geocoder(recorder)

    assert await client.search("   ") == []
    assert recorder.calls == 0


async def test_no_matches_is_an_empty_list_not_an_error():
    """Ответ на опечатку — пустой список, а не исключение."""
    client = geocoder(Recorder(httpx.Response(200, json={"generationtime_ms": 0.1})))

    assert await client.search("асдфасдф") == []


async def test_geocoder_failure_carries_its_own_message():
    client = geocoder(Recorder(httpx.ConnectError("boom")))

    with pytest.raises(ServiceUnavailable) as excinfo:
        await client.search("Москва")

    assert excinfo.value.user_message == "Геокодер недоступен, попробуй через минуту."


async def test_search_asks_for_five_variants_in_russian():
    recorder = Recorder(httpx.Response(200, json=GEOCODE_RESULTS))
    await geocoder(recorder).search("Москва")
    params = dict(httpx.URL(str(recorder.requests[0].url)).params)

    assert params["count"] == "5"
    assert params["language"] == "ru"


# --------------------------------------------------------------------------- #
# GBIF
# --------------------------------------------------------------------------- #


@pytest_asyncio.fixture
async def db(tmp_path):
    async with Database(tmp_path / "gbif.db") as database:
        yield database


@pytest.fixture(scope="module")
def catalog() -> SpeciesCatalog:
    return SpeciesCatalog()


def gbif(recorder: Recorder, db: Database) -> GbifClient:
    return GbifClient(
        httpx.AsyncClient(transport=httpx.MockTransport(recorder)), db, sleep=_no_sleep
    )


async def test_occurrence_count_is_read_and_cached(db, catalog):
    recorder = Recorder(httpx.Response(200, json={"count": 1543}))
    client = gbif(recorder, db)
    species = catalog.by_id("lasius_niger")

    assert await client.occurrence_count(species, *MOSCOW) == 1543
    assert await client.occurrence_count(species, *MOSCOW) == 1543
    assert recorder.calls == 1  # второй раз ушёл в кэш SQLite


async def test_occurrence_request_uses_a_one_degree_box(db, catalog):
    recorder = Recorder(httpx.Response(200, json={"count": 7}))
    await gbif(recorder, db).occurrence_count(catalog.by_id("lasius_niger"), *MOSCOW)
    params = dict(httpx.URL(str(recorder.requests[0].url)).params)

    assert params["scientificName"] == "Lasius niger"
    assert params["decimalLatitude"] == "54.75,56.75"
    assert params["limit"] == "0"


async def test_unconfirmed_ids_marks_only_the_empty_ones(db, catalog):
    found = catalog.by_id("lasius_niger")
    absent = catalog.by_id("oecophylla_smaragdina")
    await db.gbif_store_count(*MOSCOW, found.id, 1543)
    await db.gbif_store_count(*MOSCOW, absent.id, 0)

    recorder = Recorder(httpx.Response(200, json={"count": 0}))
    ids = await gbif(recorder, db).unconfirmed_ids([found, absent], *MOSCOW)

    assert ids == frozenset({absent.id})
    assert recorder.calls == 0  # оба ответа взяты из кэша


async def test_gbif_outage_does_not_break_the_brief(db, catalog):
    """GBIF необязателен: не ответил — считаем без проверки находок."""
    recorder = Recorder(httpx.ConnectError("boom"))
    client = gbif(recorder, db)

    assert await client.occurrence_count(catalog.by_id("lasius_niger"), *MOSCOW) is None
    assert await client.unconfirmed_ids([catalog.by_id("lasius_niger")], *MOSCOW) == frozenset()


async def test_failed_lookup_is_not_cached(db, catalog):
    recorder = Recorder(httpx.ConnectError("boom"))
    await gbif(recorder, db).occurrence_count(catalog.by_id("lasius_niger"), *MOSCOW)

    assert await db.gbif_cached_count(*MOSCOW, "lasius_niger") is None


def test_group_species_are_queried_by_genus():
    """GBIF не знает эпитета «spp.» и на такой запрос отдаёт ноль — сборные
    группы всегда получали бы «нет находок рядом», то есть проверка работала
    бы ровно наоборот."""
    from bot.services.gbif import gbif_name

    assert gbif_name("Pheidole spp.") == "Pheidole"
    assert gbif_name("Temnothorax spp.") == "Temnothorax"
    assert gbif_name("Lasius niger") == "Lasius niger"


async def test_group_species_request_uses_the_genus_key(db, catalog):
    """По имени рода GBIF отвечает нулём — ищет он только виды. Проверено
    вживую: scientificName=Pheidole даёт 0, genusKey=1321654 даёт 8676.
    Без ключа сборные группы вечно помечались бы «нет находок рядом»,
    то есть проверка присутствия работала бы наоборот."""
    recorder = Recorder(
        httpx.Response(200, json={"genusKey": 1321654}),   # species/match
        httpx.Response(200, json={"count": 8676}),          # occurrence/search
    )
    species = catalog.by_id("pheidole_spp")

    count = await gbif(recorder, db).occurrence_count(species, 21.03, 105.85)
    match_params = dict(httpx.URL(str(recorder.requests[0].url)).params)
    search_params = dict(httpx.URL(str(recorder.requests[1].url)).params)

    assert count == 8676
    assert match_params["name"] == "Pheidole"
    assert search_params["genusKey"] == "1321654"
    assert "scientificName" not in search_params


async def test_genus_key_is_resolved_once(db, catalog):
    recorder = Recorder(
        httpx.Response(200, json={"genusKey": 1321654}),
        httpx.Response(200, json={"count": 100}),
    )
    client = gbif(recorder, db)
    species = catalog.by_id("pheidole_spp")

    await client.occurrence_count(species, 21.03, 105.85)
    await client.occurrence_count(species, 30.0, 120.0)   # другая ячейка кэша

    match_calls = sum(1 for r in recorder.requests if "species/match" in str(r.url))
    assert match_calls == 1   # ключ рода не меняется


def test_species_are_not_treated_as_genera():
    from bot.services.gbif import is_genus

    assert is_genus("Pheidole spp.")
    assert is_genus("Temnothorax spp.")
    assert not is_genus("Lasius niger")
