"""Что вокруг точки на самом деле. Overpass API (OpenStreetMap), без ключей.

Смысл в том, чтобы виды подбирались не «по городу», а по тем 250 метрам,
где кипер стоит. Внутри Москвы это разница между Тверской и Лосиным Островом:
географический фильтр у них общий, а виды — разные.

Определение остаётся ПОДСКАЗКОЙ: результат показывается человеку, и он может
поправить его через /habitat. OSM размечен неровно, и спорить с тем, кто
стоит на месте и смотрит вокруг, бот не должен.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from dataclasses import dataclass, field
from typing import Awaitable, Callable

import httpx

from bot.db.queries import Database
from bot.services.http import ServiceUnavailable
from bot.services.overpass import query, split_blocks
from bot.services.species import (
    HABITAT_CITY,
    HABITAT_EDGE,
    HABITAT_FOREST,
    HABITAT_MEADOW,
    HABITAT_PARK,
    HABITAT_STEPPE,
    HABITAT_WETLAND,
)

log = logging.getLogger(__name__)

# Что вокруг: этот радиус человек обходит за вечер.
AROUND_RADIUS_M = 300
# Здания считаем вплотную. Это отдельный признак города для мест, где
# landuse не размечен вовсе: в центре Москвы OSM рисует дома, а не землю.
BUILDING_RADIUS_M = 150

# Сколько зданий рядом считать плотной застройкой. Проверено вживую:
# на Тверской их 15, в лесу — ноль.
URBAN_BUILDINGS = 8

# Ждём мало и намеренно. Запрос идёт синхронно, пока человек смотрит в экран
# после отправки булавки, а зеркал три: 40 секунд на каждое превратились бы
# в две минуты молчания. Живой Overpass отвечает за 2–5 секунд, длинный
# таймаут тратится только на мёртвые зеркала.
OVERPASS_TIMEOUT = 12.0

# Теги OSM → биотопы бота. Слева то, чем размечают карту, справа то,
# по чему размечены виды.
OSM_TO_HABITAT = {
    ("landuse", "forest"): HABITAT_FOREST,
    ("natural", "wood"): HABITAT_FOREST,
    ("natural", "water"): HABITAT_WETLAND,
    ("natural", "wetland"): HABITAT_WETLAND,
    ("natural", "marsh"): HABITAT_WETLAND,
    ("landuse", "meadow"): HABITAT_MEADOW,
    ("landuse", "farmland"): HABITAT_MEADOW,
    ("landuse", "orchard"): HABITAT_MEADOW,
    ("landuse", "vineyard"): HABITAT_MEADOW,
    ("natural", "grassland"): HABITAT_MEADOW,
    ("natural", "scrub"): HABITAT_STEPPE,
    ("natural", "heath"): HABITAT_STEPPE,
    ("natural", "sand"): HABITAT_STEPPE,
    ("leisure", "park"): HABITAT_PARK,
    ("leisure", "garden"): HABITAT_PARK,
    ("landuse", "allotments"): HABITAT_PARK,       # дачи и садовые товарищества
    ("landuse", "village_green"): HABITAT_PARK,
    ("landuse", "cemetery"): HABITAT_PARK,
    ("landuse", "recreation_ground"): HABITAT_PARK,
    ("landuse", "residential"): HABITAT_CITY,
    ("landuse", "industrial"): HABITAT_CITY,
    ("landuse", "commercial"): HABITAT_CITY,
    ("landuse", "retail"): HABITAT_CITY,
    ("landuse", "construction"): HABITAT_CITY,
    ("landuse", "railway"): HABITAT_CITY,
}

# Открытые биотопы, рядом с которыми лес читается как опушка.
# Города здесь намеренно нет: сквер с деревьями посреди Тверской — это
# по-прежнему центр города, а не лесная опушка, и виды там городские.
EDGE_CAPABLE = frozenset({HABITAT_MEADOW, HABITAT_STEPPE})

# is_in обычно возвращает вложенные полигоны сразу: парк внутри жилого
# района отдаётся вместе с ним. Побеждает самый узкий и определённый,
# город — свалка для всего остального.
PRIORITY = (
    HABITAT_WETLAND,
    HABITAT_FOREST,
    HABITAT_PARK,
    HABITAT_STEPPE,
    HABITAT_MEADOW,
    HABITAT_CITY,
)

# Два блока вывода в одном запросе. Первый — полигоны, ВНУТРИ которых стоит
# точка (`out tags`), второй — только лес поблизости (`out ids`, без тегов).
# Различаются они по наличию tags: это и позволяет разобрать один ответ на
# «где я стою» и «есть ли рядом лес», не делая двух запросов к Overpass,
# который и с одним отвечает через раз.
# Один лёгкий запрос вместо девяти подзапросов. Прежний с is_in и шестью
# блоками around честно упирался в таймаут на загруженном сервере —
# отвечал он редко не потому, что данных нет, а потому что был тяжёлым.
#
# Вода тоже берётся отсюда: natural=water попадает в тот же набор,
# отдельный блок для неё был лишним.
def _build_query() -> str:
    """Запрос собирается из OSM_TO_HABITAT — той же таблицы, по которой потом
    разбирается ответ. Иначе они разъедутся: добавишь тег в таблицу,
    а запрос его не спросит.

    Два решения, обошедшихся дорого на живой проверке:

    `wr`, а не `nwr` — узлы не берём. В Парке Горького сотни отдельных
    natural=tree, они забивали лимит, и полигон парка до нас не доезжал.

    Явный список значений, а не [~"^(landuse|natural|leisure)$"~"."] — иначе
    в выдачу лезут клумбы, ряды деревьев и спортплощадки, которые к покрову
    отношения не имеют, но место в лимите занимают.
    """
    by_key: dict[str, list[str]] = {}
    for (key, value) in OSM_TO_HABITAT:
        by_key.setdefault(key, []).append(value)
    for value in ("river", "canal"):
        by_key.setdefault("waterway", []).append(value)

    blocks = "\n".join(
        f'  wr(around:{{around}},{{lat}},{{lon}})["{key}"~"^({"|".join(sorted(values))})$"];'
        for key, values in sorted(by_key.items())
    )
    return (
        "[out:json][timeout:25];\n"
        f"(\n{blocks}\n);\n"
        "out tags center 60;\n"
        'way(around:{buildings},{lat},{lon})["building"];\n'
        "out count;\n"
    )


QUERY = _build_query()


@dataclass(frozen=True)
class Surroundings:
    """Что вокруг точки и насколько бот в этом уверен."""

    habitat: str | None = None
    # True — точка внутри размеченного полигона. False — вывод по косвенным
    # признакам, и человеку об этом стоит сказать.
    sure: bool = False
    # Что вообще нашлось в радиусе, по убыванию числа полигонов.
    # Показывается человеку, чтобы он видел основание, а не только вывод.
    mix: tuple[tuple[str, int], ...] = ()
    buildings: int = 0
    # Водоём в 500 м. Спрашивается тем же запросом: это та же точка и тот же
    # сервер, а отдельный поход стоил ещё полминуты ожидания на мёртвых
    # зеркалах — ровно из-за него бот и выглядел зависшим.
    water_nearby: bool = False

    def __bool__(self) -> bool:
        return self.habitat is not None


def _has_water(polygons: list[dict]) -> bool:
    """Водоём в наборе. Отдельного запроса не нужно — natural=water приходит
    вместе с остальным покровом."""
    for element in polygons:
        tags = element.get("tags") or {}
        if tags.get("natural") == "water" or tags.get("waterway") in ("river", "canal"):
            return True
    return False


def _count_habitats(polygons: list[dict]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for element in polygons:
        for key, value in (element.get("tags") or {}).items():
            habitat = OSM_TO_HABITAT.get((key, value))
            if habitat:
                counts[habitat] += 1
    return counts


def classify(elements: list[dict]) -> str | None:
    """Из ответа Overpass — один биотоп. None, если размечать нечем.

    Вопрос ставится строго: «внутри какого полигона я стою». Не «что есть
    в радиусе» — версия со счётом полигонов вокруг угадала 1 точку из 7,
    потому что теги OSM дробятся непредсказуемо и лес по количеству кусков
    выигрывал и у парка, и у поля.

    Отсюда же осознанный перекос в сторону точности: неверный биотоп режет
    скор вчетверо и молча искажает выдачу, а None не стоит ничему — фильтр
    просто не применяется. Поэтому лучше промолчать, чем угадать.
    """
    return survey(elements).habitat


def survey(elements: list[dict]) -> Surroundings:
    """Полный разбор окрестностей: что внутри, что вокруг, насколько уверенно."""
    inside_polygons, around_polygons, _, counts = split_blocks(elements)
    buildings = counts[0] if counts else 0

    inside = _count_habitats(inside_polygons)
    around = _count_habitats(around_polygons)
    water_nearby = _has_water(inside_polygons + around_polygons)
    mix = tuple(around.most_common())

    # Каскад от точного к грубому.
    if inside:
        # Точка внутри размеченного полигона — самый надёжный ответ.
        # is_in отдаёт вложенные разом (парк внутри жилого района),
        # побеждает самый узкий.
        base = next((h for h in PRIORITY if inside[h]), None)
        sure = base is not None
    elif buildings >= URBAN_BUILDINGS:
        # landuse под ногами нет, но вокруг стена домов: в центре города
        # OSM рисует дома, а не землепользование.
        base, sure = HABITAT_CITY, True
    elif around:
        # Узкие категории важнее общих: один полигон парка содержательнее
        # пяти кусков газона вокруг него. Поэтому сначала смотрим
        # по приоритету и только внутри самых частых — по счёту.
        top = max(around.values())
        strong = {h for h, n in around.items() if n >= max(2, top / 2)}
        base = next((h for h in PRIORITY if h in strong), None) or next(
            (h for h in PRIORITY if around[h]), None
        )
        sure = False       # только окружение — это догадка
    else:
        base, sure = None, False

    if base is None:
        return Surroundings(mix=mix, buildings=buildings, water_nearby=water_nearby)

    # Лес и открытое место в одном радиусе — это опушка. Ради этого случая
    # всё и затевалось: на границе леса и поля и ловят. Города здесь нет
    # намеренно: сквер посреди центра опушкой не делает.
    # Лес и открытое место в одном радиусе — это опушка, кто бы из них
    # ни выиграл по счёту. Стоя на границы поля и леса, кипер именно
    # на опушке и стоит.
    if around[HABITAT_FOREST] and any(around[h] for h in EDGE_CAPABLE):
        base, sure = HABITAT_EDGE, False

    return Surroundings(
        habitat=base, sure=sure, mix=mix,
        buildings=buildings, water_nearby=water_nearby,
    )


class LandcoverClient:
    def __init__(
        self,
        client: httpx.AsyncClient,
        db: Database,
        *,
        radius_m: int = AROUND_RADIUS_M,
        timeout: float = OVERPASS_TIMEOUT,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client
        self._db = db
        self._radius = radius_m
        self._timeout = timeout
        self._sleep = sleep

    async def look_around(self, lat: float, lon: float) -> Surroundings:
        """Осмотреться вокруг точки: биотоп, застройка, вода — одним запросом."""
        cached = await self._db.landcover_cached(lat, lon)
        if cached is not None:
            habitat, water = cached
            return Surroundings(
                habitat=habitat or None, sure=bool(habitat), water_nearby=water
            )

        try:
            payload = await query(
                self._client,
                QUERY.format(
                    around=AROUND_RADIUS_M,
                    buildings=BUILDING_RADIUS_M,
                    lat=lat,
                    lon=lon,
                ),
                timeout=self._timeout,
                sleep=self._sleep,
            )
        except ServiceUnavailable:
            log.warning("Overpass не ответил по %s,%s — окрестности неизвестны", lat, lon)
            return Surroundings()

        result = survey(payload.get("elements", []))
        await self._db.landcover_store(lat, lon, result.habitat or "", result.water_nearby)
        return result

    async def detect(self, lat: float, lon: float) -> str | None:
        """Биотоп вокруг точки. None — определить не удалось.

        None и «город» — разные ответы. Первый честно значит «не знаю»
        и не должен молча превращаться во второй: неверный биотоп режет
        скор вчетверо, и лучше не фильтровать вовсе, чем фильтровать неверно.
        """
        return (await self.look_around(lat, lon)).habitat
