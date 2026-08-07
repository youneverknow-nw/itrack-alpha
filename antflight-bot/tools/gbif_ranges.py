"""Сверка bbox в species.yaml с реальными координатами находок GBIF.

ПОЧЕМУ ИМЕННО ЭТО, А НЕ ПОРОГИ.

Австралийский тест: модель предложила Кэрнс, где Camponotus eastwoodi
встречается один раз за всю историю наблюдений. Формула считала правильно —
её пустили без географического фильтра, потому что Австралии в базе нет.
География весит больше погоды: неверная рамка отправляет за тысячу километров.

Координаты находок — прямое свидетельство того, где вид живёт. Этим они
отличаются от температурных порогов, которые из находок не выводятся:
запись Lasius niger в Москве говорит, что в Москве он живёт, но ничего
не говорит о том, при скольких градусах он летит.

Рамка считается по 2–98 перцентилю, а не по крайним точкам: единичный
залёт или ошибка определения иначе растянут ареал на континент.

    .venv/bin/python -m tools.gbif_ranges           # весь список
    .venv/bin/python -m tools.gbif_ranges lasius    # по подстроке id
"""

from __future__ import annotations

import asyncio
import sys

import httpx

from bot.services.gbif import gbif_name
from bot.services.species import SpeciesCatalog

GBIF_URL = "https://api.gbif.org/v1/occurrence/search"
HEADERS = {"User-Agent": "antflight-bot (species DB check)"}

PAGE = 300
MAX_RECORDS = 900
# Ниже этого числа координат рамку строить не на чем.
MIN_POINTS = 15
# Отсекаем хвосты: единичный залёт не должен растягивать ареал.
TAIL = 0.02
# На сколько градусов рамка должна разойтись, чтобы об этом стоило говорить.
NOTABLE_GAP = 3.0


def percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
    return ordered[idx]


async def occurrences(client: httpx.AsyncClient, name: str) -> list[tuple[float, float]]:
    points: list[tuple[float, float]] = []
    offset = 0
    while offset < MAX_RECORDS:
        response = await client.get(
            GBIF_URL,
            params={
                "scientificName": name,
                "hasCoordinate": "true",
                "hasGeospatialIssue": "false",
                "limit": PAGE,
                "offset": offset,
            },
            timeout=60,
            headers=HEADERS,
        )
        response.raise_for_status()
        payload = response.json()
        batch = payload.get("results", [])
        points += [
            (r["decimalLatitude"], r["decimalLongitude"])
            for r in batch
            if r.get("decimalLatitude") is not None
        ]
        if payload.get("endOfRecords") or not batch:
            break
        offset += PAGE
    return points


def observed_bbox(points: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    lats = [p[0] for p in points]
    lons = [p[1] for p in points]
    return (
        percentile(lats, TAIL), percentile(lons, TAIL),
        percentile(lats, 1 - TAIL), percentile(lons, 1 - TAIL),
    )


def declared_bbox(species) -> tuple[float, float, float, float] | None:
    boxes = [r.bbox for r in species.regions if r.bbox]
    if not boxes:
        return None
    return (
        min(b[0] for b in boxes), min(b[1] for b in boxes),
        max(b[2] for b in boxes), max(b[3] for b in boxes),
    )


def coverage(declared, observed, points) -> float:
    """Какая доля находок попадает в объявленную рамку."""
    lat_min, lon_min, lat_max, lon_max = declared
    inside = sum(
        1 for lat, lon in points
        if lat_min <= lat <= lat_max and lon_min <= lon <= lon_max
    )
    return inside / len(points)


async def check(catalog: SpeciesCatalog, pattern: str | None) -> None:
    species = [s for s in catalog.all]
    if pattern:
        species = [s for s in species if pattern.lower() in s.id.lower()]

    print(f"Сверяю рамки {len(species)} видов с координатами GBIF.\n")
    print(f"{'вид':<28}{'точек':>6}{'в рамке':>9}  заключение")
    print("-" * 96)

    misses: list[tuple[str, float, tuple]] = []
    async with httpx.AsyncClient() as client:
        for s in species:
            declared = declared_bbox(s)
            if declared is None:
                continue
            try:
                points = await occurrences(client, gbif_name(s.name_sci))
            except Exception as exc:  # noqa: BLE001 — инструмент, не рантайм
                print(f"{s.id:<28}{'—':>6}{'':>9}  {type(exc).__name__}")
                continue

            if len(points) < MIN_POINTS:
                print(f"{s.id:<28}{len(points):>6}{'':>9}  мало координат, не проверяемо")
                await asyncio.sleep(0.3)
                continue

            share = coverage(declared, observed_bbox(points), points)
            observed = observed_bbox(points)
            note = ""
            if share < 0.80:
                note = (
                    f"рамка ловит {share:.0%} находок; наблюдаемая "
                    f"[{observed[0]:.0f}, {observed[1]:.0f}, {observed[2]:.0f}, {observed[3]:.0f}]"
                )
                misses.append((s.id, share, observed))
            elif max(abs(d - o) for d, o in zip(declared, observed)) > NOTABLE_GAP * 4:
                note = "рамка сильно шире реального ареала"

            print(f"{s.id:<28}{len(points):>6}{share:>8.0%}  {note}")
            await asyncio.sleep(0.3)

    print()
    if misses:
        print(f"Рамка теряет находки у {len(misses)} видов:")
        for sid, share, obs in sorted(misses, key=lambda m: m[1]):
            print(f"  {sid:<28}{share:>5.0%}  наблюдаемая "
                  f"[{obs[0]:.1f}, {obs[1]:.1f}, {obs[2]:.1f}, {obs[3]:.1f}]")
    else:
        print("Все рамки покрывают не меньше 80% находок.")


if __name__ == "__main__":
    asyncio.run(check(SpeciesCatalog(), sys.argv[1] if len(sys.argv) > 1 else None))
