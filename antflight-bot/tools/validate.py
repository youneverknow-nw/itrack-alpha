"""Проверка скоринга на реальных датах лёта.

ЧТО ПРОВЕРЯЕТСЯ. Для каждой записи «вид + точная дата + координаты» берём
архивную погоду за весь месяц, считаем скор каждому дню и смотрим, на каком
месте оказался день, когда лёт был на самом деле.

Если модель работает, реальные даты должны стягиваться к верху списка.
Если они распределены равномерно — модель не отличает лётный вечер
от нелётного, и это надо знать.

Мера — процентиль: 0% значит первое место, 50% — середина, 100% — последнее.
Случайная модель даст в среднем 50%. Чем меньше, тем лучше.

    .venv/bin/python -m tools.validate                 # всё, что есть
    .venv/bin/python -m tools.validate "Lasius niger"  # по одному виду
"""

from __future__ import annotations

import asyncio
import collections
import json
import statistics as st
import sys

import httpx

from bot.services.scoring import WeatherSeries, date_of, score_week
from bot.services.species import SpeciesCatalog

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
HOURLY = (
    "temperature_2m,relative_humidity_2m,dew_point_2m,precipitation,"
    "surface_pressure,wind_speed_10m,wind_gusts_10m,"
    "soil_moisture_0_to_7cm,soil_temperature_0_to_7cm"
)

# Архив ERA5 идёт с сеткой ~25 км, поэтому близкие точки дают один и тот же
# ряд. Округление до 0.25° режет число запросов в разы без потери смысла.
GRID = 0.25

# Сколько записей на вид — иначе Lasius niger своими 251 перевесит всё
# остальное, и метрика станет метрикой одного вида.
PER_SPECIES = 25


def cell(lat: float, lon: float) -> tuple[float, float]:
    return (round(lat / GRID) * GRID, round(lon / GRID) * GRID)


async def month_series(client: httpx.AsyncClient, lat: float, lon: float, month: str):
    """Погода за месяц плюс двое суток до него: скорингу нужна предыстория
    для дельты давления и сравнения со вчерашним днём."""
    year, mon = int(month[:4]), int(month[5:7])
    start = f"{year}-{mon:02d}-01"
    end_year, end_mon = (year + 1, 1) if mon == 12 else (year, mon + 1)
    end = f"{end_year}-{end_mon:02d}-01"

    payload = (
        await client.get(
            ARCHIVE_URL,
            params={
                "latitude": lat, "longitude": lon,
                "start_date": start, "end_date": end,
                "hourly": HOURLY, "daily": "sunset,sunrise",
                "wind_speed_unit": "ms", "timezone": "auto",
            },
            timeout=120,
        )
    ).json()

    h = payload["hourly"]
    return WeatherSeries(
        time=h["time"], temperature_2m=h["temperature_2m"],
        dew_point_2m=h["dew_point_2m"], precipitation=h["precipitation"],
        surface_pressure=h["surface_pressure"], wind_speed_10m=h["wind_speed_10m"],
        wind_gusts_10m=h["wind_gusts_10m"],
        soil_moisture_0_to_1cm=h["soil_moisture_0_to_7cm"],
        soil_temperature_6cm=h["soil_temperature_0_to_7cm"],
        relative_humidity_2m=h["relative_humidity_2m"],
        sunset_by_date={date_of(s): s for s in payload["daily"]["sunset"] if s},
        timezone=payload.get("timezone", "UTC"),
    )


async def main(only: str | None) -> None:
    catalog = SpeciesCatalog()
    by_name = {s.name_sci: s for s in catalog.all if s.flies}
    records = json.loads(open("/tmp/gold.json", encoding="utf-8").read())

    records = [r for r in records if r["species"] in by_name]
    if only:
        records = [r for r in records if r["species"] == only]

    capped: list[dict] = []
    seen: collections.Counter[str] = collections.Counter()
    for r in records:
        if seen[r["species"]] < PER_SPECIES:
            capped.append(r)
            seen[r["species"]] += 1

    # Одна запрошенная сетка на месяц обслуживает все записи в ней.
    groups: dict[tuple, list[dict]] = collections.defaultdict(list)
    for r in capped:
        groups[(*cell(r["lat"], r["lon"]), r["date"][:7])].append(r)

    print(f"записей: {len(capped)}, видов: {len(seen)}, запросов к архиву: {len(groups)}\n")

    results: list[tuple[str, float, int, int]] = []
    async with httpx.AsyncClient() as client:
        for i, ((lat, lon, month), batch) in enumerate(groups.items(), 1):
            try:
                weather = await month_series(client, lat, lon, month)
            except Exception as exc:  # noqa: BLE001 — инструмент, не рантайм
                print(f"  [{i}/{len(groups)}] {month} {lat},{lon}: {type(exc).__name__}")
                continue

            for record in batch:
                species = by_name[record["species"]]
                days = [
                    d for d in score_week(weather, species.profile, since_date=f"{month}-01")
                    if d.date.startswith(month)
                ]
                if len(days) < 20:
                    continue
                ranked = sorted(days, key=lambda d: -d.score)
                place = next(
                    (n for n, d in enumerate(ranked, 1) if d.date == record["date"]), None
                )
                if place is None:
                    continue
                score = next(d.score for d in days if d.date == record["date"])
                results.append((record["species"], (place - 1) / (len(days) - 1), place, score))

            if i % 10 == 0:
                print(f"  обработано групп: {i}/{len(groups)}")
            await asyncio.sleep(0.2)

    if not results:
        print("нечего показывать")
        return

    pcts = [r[1] for r in results]
    print(f"\n{'='*72}\nРЕЗУЛЬТАТ по {len(results)} реальным датам лёта\n{'='*72}")
    print(f"  медианный процентиль дня лёта: {st.median(pcts):.1%}  (случайность = 50%)")
    print(f"  средний:                       {st.mean(pcts):.1%}")
    print(f"  попало в лучшую четверть дней: {sum(1 for p in pcts if p <= 0.25) / len(pcts):.0%}"
          f"   (случайность 25%)")
    print(f"  попало в худшую четверть:      {sum(1 for p in pcts if p >= 0.75) / len(pcts):.0%}")
    print(f"  скор ровно 0 (модель сказала «лёта нет»): "
          f"{sum(1 for r in results if r[3] == 0) / len(results):.0%}")

    print(f"\n{'вид':<30}{'n':>4}{'медиана':>10}{'0-скоров':>10}")
    print("-" * 56)
    by_species: dict[str, list] = collections.defaultdict(list)
    for name, pct, _, score in results:
        by_species[name].append((pct, score))
    for name, vals in sorted(by_species.items(), key=lambda kv: -len(kv[1])):
        if len(vals) < 3:
            continue
        zeros = sum(1 for _, s in vals if s == 0) / len(vals)
        print(f"{name:<30}{len(vals):>4}{st.median(v for v, _ in vals):>9.0%}{zeros:>10.0%}")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else None))
