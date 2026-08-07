"""Конвейер «точка → сводка», общий для хендлеров и планировщика.

Собирает вместе погоду, базу видов, рефрактерность из БД, пользовательские
правки порогов и (опционально) GBIF. Хендлеры не должны знать этот порядок,
а планировщик — повторять его копипастой.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from bot.db.queries import Database
from bot.services.brief import build_brief
from bot.services.gbif import GbifClient
from bot.services.scoring import WeatherSeries
from bot.services.species import Selection, SpeciesCatalog, select_for_point
from bot.services.landcover import LandcoverClient
from bot.services.weather import WeatherClient, local_now

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PointForecast:
    weather: WeatherSeries
    selection: Selection
    now_iso: str
    place: str
    lat: float
    lon: float

    @property
    def today(self) -> str:
        return self.now_iso[:10]

    def text(self) -> str:
        return build_brief(self.place, self.weather, self.selection, self.now_iso)


class Forecaster:
    def __init__(
        self,
        weather: WeatherClient,
        catalog: SpeciesCatalog,
        db: Database,
        gbif: GbifClient | None = None,
        landcover: LandcoverClient | None = None,
    ) -> None:
        self._weather = weather
        self._catalog = catalog
        self._db = db
        self._gbif = gbif
        self._landcover = landcover

    async def for_point(
        self,
        lat: float,
        lon: float,
        *,
        place: str,
        country_code: str | None = None,
        tg_id: int | None = None,
        habitat: str | None = None,
    ) -> PointForecast:
        series = await self._weather.fetch(lat, lon)
        now_iso = local_now(series).strftime("%Y-%m-%dT%H:%M")
        today = now_iso[:10]

        days_since = await self._db.days_since_map(lat, lon, today)
        overrides = await self._db.all_overrides(tg_id) if tg_id is not None else {}

        # Один осмотр вместо двух походов в Overpass: биотоп и вода — про одну
        # и ту же точку. Раздельные запросы стоили минуты ожидания на мёртвых
        # зеркалах, и бот выглядел зависшим.
        water_nearby = False
        if self._landcover is not None:
            around = await self._landcover.look_around(lat, lon)
            water_nearby = around.water_nearby
            if habitat is None and around.sure:
                habitat = around.habitat

        unconfirmed = frozenset()
        if self._gbif is not None:
            here = self._catalog.for_point(lat, lon, country_code)
            unconfirmed = await self._gbif.unconfirmed_ids(
                [s for s in here if s.flies], lat, lon
            )

        selection = select_for_point(
            self._catalog,
            series,
            lat=lat,
            lon=lon,
            since_date=today,
            country_code=country_code,
            days_since_by_id=days_since,
            unconfirmed_ids=unconfirmed,
            overrides_by_id=overrides,
            habitat=habitat,
            water_nearby=water_nearby,
        )
        return PointForecast(
            weather=series,
            selection=selection,
            now_iso=now_iso,
            place=place,
            lat=lat,
            lon=lon,
        )
