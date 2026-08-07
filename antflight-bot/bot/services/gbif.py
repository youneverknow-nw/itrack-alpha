"""Проверка присутствия вида рядом с точкой по GBIF Occurrence API.

Опционально, за флагом GBIF_ENABLED. Ноль находок в радиусе ~110 км не удаляет
вид из выдачи, а только опускает его в сортировке: отсутствие записей в базе
наблюдений — это не отсутствие вида, особенно в плохо обследованных регионах.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable, Iterable

import httpx

from bot.db.queries import Database
from bot.services.http import DEFAULT_TIMEOUT, ServiceUnavailable, request_json
from bot.services.species import Species

log = logging.getLogger(__name__)

OCCURRENCE_URL = "https://api.gbif.org/v1/occurrence/search"
MATCH_URL = "https://api.gbif.org/v1/species/match"
SEARCH_RADIUS_DEG = 1.0  # ~110 км


def gbif_name(name_sci: str) -> str:
    """«Pheidole spp.» → «Pheidole»: эпитета «spp.» в GBIF не существует."""
    return name_sci.replace(" spp.", "").strip()


def is_genus(name_sci: str) -> bool:
    """Сборная запись на род, а не на вид."""
    return " " not in gbif_name(name_sci)


class GbifClient:
    def __init__(
        self,
        client: httpx.AsyncClient,
        db: Database,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client
        self._db = db
        self._timeout = timeout
        self._sleep = sleep
        # Ключи родов живут вечно, тянуть их из сети каждый раз незачем.
        self._genus_keys: dict[str, int | None] = {}

    async def _genus_key(self, genus: str) -> int | None:
        """Числовой ключ рода.

        Обязателен для сборных записей: по параметру scientificName GBIF
        находит только виды и на «Pheidole» отвечает нулём. Проверено —
        по имени 0 находок, по ключу 8676. Без этого Pheidole и Temnothorax
        всегда помечались бы как «нет находок рядом», то есть проверка
        присутствия работала бы ровно наоборот.
        """
        if genus in self._genus_keys:
            return self._genus_keys[genus]
        try:
            payload = await request_json(
                self._client,
                MATCH_URL,
                {"name": genus, "rank": "GENUS", "kingdom": "Animalia"},
                service="gbif",
                timeout=self._timeout,
                sleep=self._sleep,
            )
        except ServiceUnavailable:
            return None
        key = payload.get("genusKey") or payload.get("usageKey")
        self._genus_keys[genus] = key
        return key

    async def occurrence_count(self, species: Species, lat: float, lon: float) -> int | None:
        """Число находок вида рядом. None — проверить не удалось.

        Кэш в SQLite на 30 суток: запросы к GBIF медленные, а ареалы не меняются.
        """
        cached = await self._db.gbif_cached_count(lat, lon, species.id)
        if cached is not None:
            return cached

        name = gbif_name(species.name_sci)
        if not name:
            return None

        if is_genus(name):
            key = await self._genus_key(name)
            if key is None:
                return None
            taxon = {"genusKey": key}
        else:
            taxon = {"scientificName": name}

        try:
            payload = await request_json(
                self._client,
                OCCURRENCE_URL,
                {
                    **taxon,
                    "decimalLatitude": f"{lat - SEARCH_RADIUS_DEG},{lat + SEARCH_RADIUS_DEG}",
                    "decimalLongitude": f"{lon - SEARCH_RADIUS_DEG},{lon + SEARCH_RADIUS_DEG}",
                    "limit": 0,
                },
                service="gbif",
                timeout=self._timeout,
                sleep=self._sleep,
            )
        except ServiceUnavailable:
            # GBIF необязателен: молча считаем без проверки, а не роняем сводку.
            log.warning("GBIF не ответил по %s, считаю без проверки находок", name)
            return None

        count = int(payload.get("count", 0))
        await self._db.gbif_store_count(lat, lon, species.id, count)
        return count

    async def unconfirmed_ids(
        self, species: Iterable[Species], lat: float, lon: float
    ) -> frozenset[str]:
        """id видов, у которых рядом нет ни одной подтверждённой находки."""
        candidates = list(species)
        counts = await asyncio.gather(
            *(self.occurrence_count(s, lat, lon) for s in candidates)
        )
        return frozenset(s.id for s, c in zip(candidates, counts) if c == 0)
