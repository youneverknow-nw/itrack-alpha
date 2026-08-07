"""База видов: загрузка YAML, отбор под точку, ранжирование по скору.

I/O здесь ровно одно — чтение species.yaml с диска. Погоду и days_since
передаёт вызывающий код, к сети и к БД модуль не ходит.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

import yaml

from bot.services.scoring import (
    DayScore,
    SpeciesProfile,
    WeatherSeries,
    best_day,
    score_week,
)

STATUS_DOMINANT = "dominant"
STATUS_INTERESTING = "interesting"
STATUSES = (STATUS_DOMINANT, STATUS_INTERESTING)

# Биотопы. Словарь намеренно короткий: это то, что человек выбирает,
# оглядевшись вокруг себя, а не то, что различает геоботаник.
HABITAT_CITY = "city"
HABITAT_PARK = "park"
HABITAT_MEADOW = "meadow"
HABITAT_FOREST = "forest"
HABITAT_EDGE = "forest_edge"
HABITAT_WETLAND = "wetland"
HABITAT_STEPPE = "steppe"

HABITATS = (
    HABITAT_CITY,
    HABITAT_PARK,
    HABITAT_MEADOW,
    HABITAT_FOREST,
    HABITAT_EDGE,
    HABITAT_WETLAND,
    HABITAT_STEPPE,
)

# Во сколько раз режется скор вида, которого в этом биотопе быть не должно.
# Не ноль намеренно: разметка биотопов — оценка, а границы у них рваные.
# Городской парк размером с Лосиный Остров это уже лес, и вид оттуда никуда
# не девается. Ноль соврал бы уверенно, 0.25 честно говорит «вряд ли».
HABITAT_MISMATCH_FACTOR = 0.25

# Прибавка за водоём в пределах 500 м. Маленькая намеренно: она компенсирует
# слепоту погодной сетки (1–11 км) к локальному озеру, где ниже VPD и влажнее
# почва. То, что у воды маток видно лучше — это про сбор, а не про вероятность
# лёта, и живёт отдельной строкой в сводке, а не в процентах.
WATER_BONUS = 1.08

# Ниже этого числа видов регион считаем незаполненным и говорим об этом прямо,
# а не подтягиваем молча соседний.
MIN_SPECIES_PER_REGION = 4

DEFAULT_SPECIES_PATH = Path(__file__).resolve().parent.parent / "data" / "species.yaml"


class SpeciesDataError(ValueError):
    """Битая запись в species.yaml. Поднимается на загрузке, а не в рантайме."""


# --------------------------------------------------------------------------- #
# Модель записи
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Region:
    """Где вид встречается. bbox — [lat_min, lon_min, lat_max, lon_max]."""

    bbox: tuple[float, float, float, float] | None = None
    countries: frozenset[str] = frozenset()

    def contains(self, lat: float, lon: float, country_code: str | None) -> bool:
        """Критерии внутри записи складываются по ИЛИ: страна подходит и без
        попадания в bbox, и наоборот. Так вид, заданный и рамкой, и списком
        стран, не теряется на границе рамки."""
        if self.bbox is not None:
            lat_min, lon_min, lat_max, lon_max = self.bbox
            if lat_min <= lat <= lat_max and lon_min <= lon <= lon_max:
                return True
        return bool(country_code) and country_code.upper() in self.countries

    @classmethod
    def from_dict(cls, raw: dict, species_id: str) -> "Region":
        bbox = raw.get("bbox")
        if bbox is not None:
            if len(bbox) != 4:
                raise SpeciesDataError(
                    f"{species_id}: bbox должен быть [lat_min, lon_min, lat_max, lon_max]"
                )
            bbox = tuple(float(v) for v in bbox)
            if bbox[0] > bbox[2] or bbox[1] > bbox[3]:
                raise SpeciesDataError(f"{species_id}: у bbox перепутаны углы: {bbox}")
        countries = frozenset(c.upper() for c in raw.get("countries", ()))
        if bbox is None and not countries:
            raise SpeciesDataError(f"{species_id}: в regions нужен либо bbox, либо countries")
        return cls(bbox=bbox, countries=countries)


@dataclass(frozen=True)
class Species:
    id: str
    name_ru: str
    name_sci: str
    status: str
    regions: tuple[Region, ...]
    months: frozenset[int]
    founding: str
    note: str
    tactics: str
    # Где вид реально живёт. Пустое множество — вид не размечен, и тогда
    # биотоп на него не влияет: молчание в данных не повод занижать скор.
    habitats: frozenset[str] = frozenset()
    # Для founding=parasitic — id вида-хозяина. В сводку не выводится:
    # бот отвечает на «где и с какой вероятностью», а не на «как заводить».
    host: str | None = None
    # Охраняемый вид. Выводится отдельной строкой: это про «ехать или нет»,
    # а точнее — «можно ли брать», и узнать об этом надо до выезда.
    protected: str = ""
    # None у видов без лёта маток (budding, gamergate) — считать им нечего.
    profile: SpeciesProfile | None = None

    @property
    def flies(self) -> bool:
        return self.profile is not None

    def occurs_at(self, lat: float, lon: float, country_code: str | None = None) -> bool:
        return any(r.contains(lat, lon, country_code) for r in self.regions)

    def in_season(self, month: int) -> bool:
        return not self.months or month in self.months

    def suits_habitat(self, habitat: str | None) -> bool:
        """Живёт ли вид в таком месте.

        Неизвестный биотоп и неразмеченный вид считаются подходящими: штрафовать
        за отсутствие данных нельзя, иначе сводка схлопнется у всех, кто просто
        не проходил онбординг.
        """
        return not habitat or not self.habitats or habitat in self.habitats

    def habitat_factor(self, habitat: str | None) -> float:
        return 1.0 if self.suits_habitat(habitat) else HABITAT_MISMATCH_FACTOR

    @classmethod
    def from_dict(cls, raw: dict) -> "Species":
        species_id = raw.get("id")
        if not species_id:
            raise SpeciesDataError(f"запись без id: {raw!r}")

        status = raw.get("status")
        if status not in STATUSES:
            raise SpeciesDataError(f"{species_id}: status должен быть одним из {STATUSES}, а не {status!r}")

        regions = tuple(Region.from_dict(r, species_id) for r in raw.get("regions", ()))
        if not regions:
            raise SpeciesDataError(f"{species_id}: нет ни одной записи в regions")

        founding = raw.get("founding", "claustral")
        if founding == "parasitic" and not raw.get("host"):
            raise SpeciesDataError(f"{species_id}: founding=parasitic требует host")

        habitats = frozenset(raw.get("habitats", ()))
        unknown = habitats - set(HABITATS)
        if unknown:
            raise SpeciesDataError(
                f"{species_id}: неизвестные биотопы {sorted(unknown)}, "
                f"допустимы {list(HABITATS)}"
            )

        # Пороги нужны только тем, кто вообще летает.
        profile = None
        if founding not in ("budding", "gamergate"):
            try:
                profile = SpeciesProfile.from_dict(raw)
            except (KeyError, ValueError) as exc:
                raise SpeciesDataError(f"{species_id}: {exc}") from exc

        return cls(
            id=species_id,
            name_ru=raw.get("name_ru", species_id),
            name_sci=raw.get("name_sci", ""),
            status=status,
            regions=regions,
            months=frozenset(raw.get("months", ())),
            habitats=habitats,
            founding=founding,
            note=(raw.get("note") or "").strip(),
            tactics=(raw.get("tactics") or "").strip(),
            host=raw.get("host"),
            protected=(raw.get("protected") or "").strip(),
            profile=profile,
        )


# --------------------------------------------------------------------------- #
# Каталог с горячей перезагрузкой
# --------------------------------------------------------------------------- #


class SpeciesCatalog:
    """species.yaml, перечитываемый при изменении mtime.

    Артём правит базу руками прямо на машине с ботом, и перезапуск ради одной
    поправленной цифры — лишний шаг. Поэтому проверяем mtime перед каждым
    обращением: stat() дешевле, чем разбор YAML, и куда дешевле рестарта.
    """

    def __init__(self, path: Path | str = DEFAULT_SPECIES_PATH) -> None:
        self.path = Path(path)
        self._species: tuple[Species, ...] = ()
        self._mtime_ns: int | None = None

    @property
    def all(self) -> tuple[Species, ...]:
        self._reload_if_changed()
        return self._species

    def by_id(self, species_id: str) -> Species | None:
        return next((s for s in self.all if s.id == species_id), None)

    def for_point(
        self, lat: float, lon: float, country_code: str | None = None
    ) -> tuple[Species, ...]:
        return tuple(s for s in self.all if s.occurs_at(lat, lon, country_code))

    def _reload_if_changed(self) -> None:
        mtime_ns = self.path.stat().st_mtime_ns
        if mtime_ns == self._mtime_ns:
            return
        self._species = self._load()
        self._mtime_ns = mtime_ns

    def _load(self) -> tuple[Species, ...]:
        with self.path.open(encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or []
        if not isinstance(raw, list):
            raise SpeciesDataError(f"{self.path}: ожидался список записей, пришёл {type(raw).__name__}")

        species = tuple(Species.from_dict(item) for item in raw)

        ids = [s.id for s in species]
        duplicates = {i for i in ids if ids.count(i) > 1}
        if duplicates:
            raise SpeciesDataError(f"{self.path}: повторяющиеся id: {sorted(duplicates)}")

        known = {s.id for s in species}
        for s in species:
            if s.host and s.host not in known:
                raise SpeciesDataError(f"{s.id}: host {s.host!r} не найден в базе")
        return species


# --------------------------------------------------------------------------- #
# Скоринг и отбор
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ScoredSpecies:
    species: Species
    days: list[DayScore]
    best: DayScore
    # GBIF не нашёл находок в радиусе ~110 км. Вид не удаляем — опускаем в
    # сортировке: отсутствие записей в базе наблюдений это не отсутствие вида.
    unconfirmed_nearby: bool = False
    # Биотоп пользователя виду не подходит: скор уже урезан, осталось сказать.
    habitat_mismatch: bool = False
    # В 500 м есть водоём: скор чуть выше, и это стоит упомянуть в тактике.
    water_nearby: bool = False

    @property
    def score(self) -> int:
        return self.best.score

    @property
    def sort_key(self) -> tuple[int, int]:
        return (0 if self.unconfirmed_nearby else 1, self.score)


@dataclass(frozen=True)
class Selection:
    dominant: tuple[ScoredSpecies, ...]
    interesting: tuple[ScoredSpecies, ...]
    no_flight: tuple[Species, ...]
    region_species_count: int
    water_nearby: bool = False
    # Все посчитанные виды в порядке убывания, включая не попавшие в сводку.
    # Из этого списка живёт /species, где показываются и те, что ниже порога.
    all_scored: tuple[ScoredSpecies, ...] = ()

    @property
    def region_is_thin(self) -> bool:
        """Регион не заполнен — об этом надо сказать прямо, а не молча
        подтягивать соседний."""
        return self.region_species_count < MIN_SPECIES_PER_REGION

    @property
    def scored(self) -> tuple[ScoredSpecies, ...]:
        """Только то, что уходит в сводку: по два вида из каждой группы."""
        return self.dominant + self.interesting


def score_species(
    species: Species,
    weather: WeatherSeries,
    *,
    since_date: str,
    days_since: float | None = None,
    unconfirmed_nearby: bool = False,
    habitat: str | None = None,
    water_nearby: bool = False,
) -> ScoredSpecies | None:
    """Скор одного вида на весь горизонт прогноза. None — если вид не летает."""
    if species.profile is None:
        return None
    days = score_week(
        weather,
        species.profile,
        days_since=days_since,
        since_date=since_date,
        site_factor=species.habitat_factor(habitat) * (WATER_BONUS if water_nearby else 1.0),
    )
    top = best_day(days)
    if top is None:
        return None
    return ScoredSpecies(
        species=species,
        days=days,
        best=top,
        unconfirmed_nearby=unconfirmed_nearby,
        habitat_mismatch=not species.suits_habitat(habitat),
        water_nearby=water_nearby,
    )


def select_for_point(
    catalog: SpeciesCatalog,
    weather: WeatherSeries,
    *,
    lat: float,
    lon: float,
    since_date: str,
    country_code: str | None = None,
    days_since_by_id: dict[str, float] | None = None,
    unconfirmed_ids: frozenset[str] = frozenset(),
    overrides_by_id: dict[str, dict[str, float]] | None = None,
    habitat: str | None = None,
    water_nearby: bool = False,
    per_status: int = 2,
) -> Selection:
    """Полный конвейер отбора: гео → сезон → скор → сортировка → по 2 из группы.

    since_date — локальная дата точки, с которой начинается сводка: в ряду есть
    past_days=2, и прошлое в выдачу попадать не должно.
    """
    days_since_by_id = days_since_by_id or {}
    overrides_by_id = overrides_by_id or {}
    month = int(since_date[5:7])

    here = catalog.for_point(lat, lon, country_code)
    seasonal = [s for s in here if s.flies and s.in_season(month)]

    scored: list[ScoredSpecies] = []
    for species in seasonal:
        # Правки из /profile накладываются поверх YAML на лету: сама база
        # остаётся общей, а пороги — персональными.
        patch = overrides_by_id.get(species.id)
        if patch:
            species = replace(species, profile=species.profile.with_overrides(patch))

        result = score_species(
            species,
            weather,
            since_date=since_date,
            days_since=days_since_by_id.get(species.id),
            unconfirmed_nearby=species.id in unconfirmed_ids,
            habitat=habitat,
            water_nearby=water_nearby,
        )
        if result is not None:
            scored.append(result)

    scored.sort(key=lambda s: s.sort_key, reverse=True)

    def top(status: str) -> tuple[ScoredSpecies, ...]:
        return tuple(s for s in scored if s.species.status == status)[:per_status]

    dominant, interesting = top(STATUS_DOMINANT), top(STATUS_INTERESTING)

    return Selection(
        dominant=dominant,
        interesting=interesting,
        # Виды без лёта маток показываем независимо от месяца: у них нет сезона,
        # есть только заметка «ловить нечего».
        no_flight=tuple(s for s in here if not s.flies),
        region_species_count=len(here),
        water_nearby=water_nearby,
        all_scored=tuple(scored),
    )
