"""Тесты базы видов: загрузка YAML, гео- и сезонный фильтр, отбор в сводку."""

from __future__ import annotations

import os
import textwrap

import pytest

from bot.services.species import (
    MIN_SPECIES_PER_REGION,
    Region,
    Species,
    SpeciesCatalog,
    SpeciesDataError,
    select_for_point,
)
from tests.fixtures import HourSpec, build_series

MOSCOW = (55.75, 37.62)
HANOI = (21.03, 105.85)
REYKJAVIK = (64.15, -21.94)  # вне всех bbox базы

SUMMER_START = "2026-07-14T00:00"
SUMMER_DATE = "2026-07-16"


@pytest.fixture(scope="module")
def catalog() -> SpeciesCatalog:
    """Настоящая bot/data/species.yaml, а не выдуманная — половина смысла
    этих тестов в том, чтобы поймать опечатку в самой базе."""
    return SpeciesCatalog()


@pytest.fixture
def summer_weather():
    """Тёплый влажный вечер, одинаковый все семь суток."""
    return build_series(
        [HourSpec(temp=26, dew=23, wind=1.5, soil=0.26, pressure=1010)] * 24 * 7,
        start=SUMMER_START,
        sunset="21:00",
    )


# --------------------------------------------------------------------------- #
# Сама база
# --------------------------------------------------------------------------- #


def test_bundled_catalog_loads(catalog):
    assert len(catalog.all) >= 20


def test_every_flying_species_has_a_profile(catalog):
    for species in catalog.all:
        if species.founding in ("budding", "gamergate"):
            assert species.profile is None, species.id
        else:
            assert species.profile is not None, species.id


def test_parasitic_species_point_at_a_real_host(catalog):
    parasitic = [s for s in catalog.all if s.founding == "parasitic"]
    assert parasitic, "в стартовом наборе должен быть хотя бы один паразит"
    for species in parasitic:
        assert catalog.by_id(species.host) is not None


def test_scientific_names_have_no_stray_qualifiers(catalog):
    """Латынь — ключ к GBIF. «Camponotus ligniperda» вместо «ligniperdus»
    молча ломала проверку присутствия: GBIF такого вида не знает.
    Сборные группы допустимы только через «spp.», которое gbif.py обрезает."""
    for species in catalog.all:
        name = species.name_sci
        assert name, species.id
        assert name[0].isupper(), species.id
        words = name.replace(" spp.", "").split()
        assert 1 <= len(words) <= 2, f"{species.id}: странная латынь {name!r}"
        if len(words) == 2:
            assert words[1].islower(), f"{species.id}: эпитет с заглавной"


def test_no_duplicate_scientific_names(catalog):
    """Polyrhachis vicina оказался синонимом P. dives, и один вид сидел
    в базе дважды, конкурируя сам с собой за место в выдаче."""
    names = [s.name_sci for s in catalog.all]
    duplicates = {n for n in names if names.count(n) > 1}
    assert not duplicates, f"повторяющаяся латынь: {sorted(duplicates)}"


def test_every_species_has_note_and_tactics(catalog):
    for species in catalog.all:
        assert species.note, species.id
        assert species.tactics, species.id


def test_estimated_thresholds_are_marked_in_yaml(catalog):
    """Каждое значение vpd/почвы — оценка, и это должно быть видно глазами
    прямо в файле, иначе через месяц не отличишь замер от экстраполяции."""
    text = catalog.path.read_text(encoding="utf-8")
    estimated = sum(1 for line in text.splitlines() if "# оценка" in line)
    flying = [s for s in catalog.all if s.flies]

    # Минимум по три пометки на летающий вид: vpd_max, vpd_ceiling, soil_moisture_min.
    assert estimated >= len(flying) * 3


def test_lasius_niger_keeps_measured_thresholds(catalog):
    """13 °C и 6,3 м/с — замеры из Flying Ant Survey, не оценка."""
    profile = catalog.by_id("lasius_niger").profile
    assert profile.temp_floor == 13
    assert profile.wind_ceiling == 6.3


# --------------------------------------------------------------------------- #
# География
# --------------------------------------------------------------------------- #


def test_region_matches_by_bbox():
    region = Region(bbox=(36.0, 20.0, 70.0, 60.0))
    assert region.contains(*MOSCOW, None)
    assert not region.contains(*HANOI, None)


def test_region_matches_by_country_code():
    region = Region(countries=frozenset({"VN", "TH"}))
    assert region.contains(*HANOI, "vn")  # регистр не важен
    assert not region.contains(*HANOI, "RU")
    assert not region.contains(*HANOI, None)


def test_region_requires_bbox_or_countries():
    with pytest.raises(SpeciesDataError):
        Region.from_dict({}, "test_species")


def test_region_rejects_swapped_bbox_corners():
    with pytest.raises(SpeciesDataError):
        Region.from_dict({"bbox": [70.0, 20.0, 36.0, 60.0]}, "test_species")


def test_point_outside_all_bboxes_returns_empty_list_not_error(catalog):
    assert catalog.for_point(*REYKJAVIK) == ()


def test_moscow_and_hanoi_get_different_species(catalog):
    moscow = {s.id for s in catalog.for_point(*MOSCOW)}
    hanoi = {s.id for s in catalog.for_point(*HANOI)}

    assert "lasius_niger" in moscow and "lasius_niger" not in hanoi
    assert "oecophylla_smaragdina" in hanoi and "oecophylla_smaragdina" not in moscow
    assert not moscow & hanoi


# --------------------------------------------------------------------------- #
# Сезон
# --------------------------------------------------------------------------- #


def test_month_outside_months_excludes_species(catalog):
    lasius = catalog.by_id("lasius_niger")  # months 6-8
    assert lasius.in_season(7)
    assert not lasius.in_season(11)


def test_selection_drops_out_of_season_species(catalog, summer_weather):
    january = build_series(
        [HourSpec(temp=26, dew=23, wind=1.5, soil=0.26, pressure=1010)] * 24 * 7,
        start="2026-01-14T00:00",
        sunset="16:30",
    )
    summer = select_for_point(catalog, summer_weather, lat=MOSCOW[0], lon=MOSCOW[1], since_date=SUMMER_DATE)
    winter = select_for_point(catalog, january, lat=MOSCOW[0], lon=MOSCOW[1], since_date="2026-01-16")

    assert summer.scored
    assert not winter.scored  # в январе в Подмосковье не летит никто
    assert winter.region_species_count > 0  # но виды для точки в базе есть


# --------------------------------------------------------------------------- #
# Отбор в сводку
# --------------------------------------------------------------------------- #


def test_selection_takes_two_of_each_status(catalog, summer_weather):
    selection = select_for_point(
        catalog, summer_weather, lat=MOSCOW[0], lon=MOSCOW[1], since_date=SUMMER_DATE
    )

    assert len(selection.dominant) == 2
    assert len(selection.interesting) == 2
    assert all(s.species.status == "dominant" for s in selection.dominant)
    assert all(s.species.status == "interesting" for s in selection.interesting)


def test_selection_is_sorted_by_best_score(catalog, summer_weather):
    selection = select_for_point(
        catalog, summer_weather, lat=MOSCOW[0], lon=MOSCOW[1], since_date=SUMMER_DATE
    )
    scores = [s.score for s in selection.dominant]

    assert scores == sorted(scores, reverse=True)


def test_gbif_unconfirmed_species_sinks_but_survives(catalog, summer_weather):
    """«Нет находок рядом» опускает вид в сортировке, но не удаляет его."""
    plain = select_for_point(
        catalog, summer_weather, lat=MOSCOW[0], lon=MOSCOW[1], since_date=SUMMER_DATE
    )
    leader = plain.dominant[0].species.id

    sunk = select_for_point(
        catalog,
        summer_weather,
        lat=MOSCOW[0],
        lon=MOSCOW[1],
        since_date=SUMMER_DATE,
        unconfirmed_ids=frozenset({leader}),
    )

    assert sunk.dominant[0].species.id != leader          # опустился
    assert leader in {s.species.id for s in sunk.all_scored}  # но не выпал
    assert sunk.all_scored[-1].species.id == leader        # ушёл в самый низ


def test_recent_flight_lowers_that_species_only(catalog, summer_weather):
    kwargs = dict(lat=MOSCOW[0], lon=MOSCOW[1], since_date=SUMMER_DATE)
    plain = select_for_point(catalog, summer_weather, **kwargs)
    leader = plain.dominant[0]

    after = select_for_point(
        catalog, summer_weather, days_since_by_id={leader.species.id: 0}, **kwargs
    )
    same = next(s for s in after.all_scored if s.species.id == leader.species.id)

    assert same.score == pytest.approx(leader.score * 0.4, abs=1)

    # Рефрактерность бьёт по одному виду, соседей не задевает.
    untouched = {s.species.id: s.score for s in plain.all_scored if s.species.id != leader.species.id}
    for scored in after.all_scored:
        if scored.species.id in untouched:
            assert scored.score == untouched[scored.species.id]


def test_non_flying_species_are_listed_separately(catalog, summer_weather):
    selection = select_for_point(
        catalog, summer_weather, lat=HANOI[0], lon=HANOI[1], since_date=SUMMER_DATE
    )
    no_flight_ids = {s.id for s in selection.no_flight}

    assert "anoplolepis_gracilipes" in no_flight_ids
    assert "diacamma_rugosum" in no_flight_ids
    # И ни одного из них нет среди тех, кому посчитали проценты.
    assert not no_flight_ids & {s.species.id for s in selection.scored}


def test_thin_region_is_reported(catalog, summer_weather, tmp_path):
    """Меньше четырёх видов на точку — сказать прямо, а не добирать соседний
    регион молча."""
    thin = tmp_path / "species.yaml"
    thin.write_text(
        textwrap.dedent(
            """
            - id: lonely_ant
              name_ru: Одинокий муравей
              name_sci: Formica solitaria
              status: dominant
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
    selection = select_for_point(
        SpeciesCatalog(thin), summer_weather, lat=MOSCOW[0], lon=MOSCOW[1], since_date=SUMMER_DATE
    )

    assert selection.region_species_count == 1
    assert selection.region_is_thin

    full = select_for_point(catalog, summer_weather, lat=MOSCOW[0], lon=MOSCOW[1], since_date=SUMMER_DATE)
    assert full.region_species_count >= MIN_SPECIES_PER_REGION
    assert not full.region_is_thin


# --------------------------------------------------------------------------- #
# Горячая перезагрузка
# --------------------------------------------------------------------------- #


def _minimal_yaml(temp_min: int) -> str:
    return textwrap.dedent(
        f"""
        - id: test_ant
          name_ru: Тестовый муравей
          name_sci: Formica testa
          status: dominant
          regions:
            - bbox: [50.0, 30.0, 60.0, 45.0]
          months: [7]
          peak_months: [7]
          anchor: sunset
          win_start_min: -90
          win_end_min: 60
          temp_min: {temp_min}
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
    )


def test_catalog_reloads_when_file_changes(tmp_path):
    """Артём правит YAML руками на живой машине — рестарт ради одной цифры
    он делать не должен."""
    path = tmp_path / "species.yaml"
    path.write_text(_minimal_yaml(20), encoding="utf-8")
    catalog = SpeciesCatalog(path)

    assert catalog.by_id("test_ant").profile.temp_min == 20

    path.write_text(_minimal_yaml(18), encoding="utf-8")
    # mtime на macOS имеет наносекундное разрешение, но записи внутри одного
    # теста могут уложиться в одну и ту же отметку — сдвигаем её явно.
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))

    assert catalog.by_id("test_ant").profile.temp_min == 18


def test_catalog_does_not_reparse_untouched_file(tmp_path):
    path = tmp_path / "species.yaml"
    path.write_text(_minimal_yaml(20), encoding="utf-8")
    catalog = SpeciesCatalog(path)

    first = catalog.all
    assert catalog.all is first  # тот же объект, повторного разбора не было


# --------------------------------------------------------------------------- #
# Валидация битых записей
# --------------------------------------------------------------------------- #


def test_unknown_status_fails_loudly_on_load(tmp_path):
    path = tmp_path / "species.yaml"
    path.write_text(_minimal_yaml(20).replace("status: dominant", "status: неведомое"), encoding="utf-8")

    with pytest.raises(SpeciesDataError, match="status"):
        SpeciesCatalog(path).all


def test_parasitic_without_host_fails_loudly_on_load(tmp_path):
    path = tmp_path / "species.yaml"
    path.write_text(
        _minimal_yaml(20).replace("founding: claustral", "founding: parasitic"), encoding="utf-8"
    )

    with pytest.raises(SpeciesDataError, match="host"):
        SpeciesCatalog(path).all


def test_unknown_host_id_fails_loudly_on_load(tmp_path):
    path = tmp_path / "species.yaml"
    path.write_text(
        _minimal_yaml(20).replace(
            "founding: claustral", "founding: parasitic\n  host: nonexistent_ant"
        ),
        encoding="utf-8",
    )

    with pytest.raises(SpeciesDataError, match="не найден"):
        SpeciesCatalog(path).all


def test_duplicate_ids_are_rejected(tmp_path):
    path = tmp_path / "species.yaml"
    path.write_text(_minimal_yaml(20) + _minimal_yaml(22), encoding="utf-8")

    with pytest.raises(SpeciesDataError, match="повторяющиеся id"):
        SpeciesCatalog(path).all


def test_species_from_dict_requires_regions():
    with pytest.raises(SpeciesDataError, match="regions"):
        Species.from_dict({"id": "x", "status": "dominant", "regions": []})
