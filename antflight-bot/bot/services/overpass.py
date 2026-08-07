"""Тонкий слой над Overpass API: зеркала и разбор ответа.

Общественный overpass-api.de регулярно отдаёт 429 и 504 — на живой проверке
он не ответил ни разу из пяти. Поэтому зеркала перебираются по очереди,
и первое ответившее выигрывает.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Awaitable, Callable

import httpx

from bot.services.http import ServiceUnavailable, request_json

log = logging.getLogger(__name__)

# Порядок проверен вживую замером: VK отвечал за 13 с и правильно, основной
# сервер отдавал 504, остальные уходили в таймаут.
#
# overpass.osm.ch сюда НЕ входит намеренно, хотя он самый быстрый (0.5 с):
# это швейцарский инстанс, и за пределами Швейцарии он отвечает пустым
# списком. Пустой ответ неотличим от «место не размечено» и осел бы
# в кэше на полгода — молчаливая ложь хуже честной ошибки.
MIRRORS = (
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
)

# Рабочее зеркало отвечает за 13 с под нагрузкой — с таймаутом 8 с мы рубили
# как раз тех, кто вот-вот ответил бы. Первое зеркало ждём дольше, остальные
# коротко: если основное молчит, шансов у запасных немного.
DEFAULT_TIMEOUT = 20.0
FALLBACK_TIMEOUT = 8.0

# Предохранитель. Если не ответило ни одно зеркало, следующие вызовы
# возвращаются мгновенно: без него каждая команда снова тратила бы полминуты
# на перебор тех же трупов.
COOLDOWN_S = 600.0


class _Breaker:
    """Помнит, что Overpass лежит, и не даёт долбиться в него зря."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._down_until = 0.0

    @property
    def is_open(self) -> bool:
        return self._clock() < self._down_until

    def trip(self, cooldown: float = COOLDOWN_S) -> None:
        self._down_until = self._clock() + cooldown

    def reset(self) -> None:
        self._down_until = 0.0


breaker = _Breaker()


async def query(
    client: httpx.AsyncClient,
    ql: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    mirrors: tuple[str, ...] = MIRRORS,
) -> dict:
    """Один запрос, по одной попытке на зеркало.

    Ретраить одно и то же перегруженное зеркало смысла нет — быстрее уйти
    на следующее. Общее число попыток равно числу зеркал.
    """
    if breaker.is_open:
        raise ServiceUnavailable("overpass")

    last: ServiceUnavailable | None = None
    for position, url in enumerate(mirrors):
        try:
            payload = await request_json(
                client,
                url,
                {"data": ql},
                service="overpass",
                retries=1,
                timeout=timeout if position == 0 else FALLBACK_TIMEOUT,
                sleep=sleep,
            )
        except ServiceUnavailable as exc:
            log.warning("зеркало %s не ответило", url)
            last = exc
        else:
            breaker.reset()
            return payload

    log.warning("Overpass не отвечает, пропускаю его %.0f мин", COOLDOWN_S / 60)
    breaker.trip()
    raise last if last else ServiceUnavailable("overpass")


def split_blocks(elements: list[dict]) -> tuple[list[dict], list[dict], int, list[int]]:
    """Разбирает ответ на четыре блока одного запроса.

    Overpass не помечает, из какого блока пришёл элемент, но блоки выводятся
    по-разному, и по форме их видно:
      `out tags`         — теги без центра: полигоны, ВНУТРИ которых точка;
      `out tags center`  — теги и center: полигоны в радиусе вокруг;
      `out ids`          — голые id: лес поблизости;
      `out count`        — элементы типа "count": счётчики по порядку запроса.
    Так один запрос отвечает сразу на четыре вопроса, а не четыре запроса
    к серверу, который и на один отвечает через раз.
    """
    inside: list[dict] = []
    around: list[dict] = []
    forest_nearby = 0
    counts: list[int] = []

    for element in elements:
        if element.get("type") == "count":
            # Счётчики идут в том же порядке, в каком стоят out count
            # в запросе. Различать их иначе нечем.
            counts.append(int((element.get("tags") or {}).get("total", 0)))
        elif element.get("tags"):
            (around if element.get("center") else inside).append(element)
        else:
            forest_nearby += 1

    return inside, around, forest_nearby, counts
