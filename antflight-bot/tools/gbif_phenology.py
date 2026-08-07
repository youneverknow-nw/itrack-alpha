"""Сверка months в species.yaml с реальными находками GBIF.

ЧТО ЭТО ИЗМЕРЯЕТ, И ЧТО НЕТ.

GBIF отдаёт помесячное распределение всех находок вида в заданной рамке.
Подавляющее большинство этих находок — рабочие на тропинках и фотографии
в iNaturalist, а не крылатые матки. Поэтому:

  можно — проверить ГРАНИЦЫ сезона: если я объявил месяц, в котором вид
          вообще не находят, это ошибка в базе;
  нельзя — определить peak_months: пик наблюдений это пик активности
          колонии, а лёт занимает в нём несколько вечеров.

Инструмент разработческий, в рантайм бота не входит. Запуск:

    .venv/bin/python -m tools.gbif_phenology            # весь список
    .venv/bin/python -m tools.gbif_phenology lasius     # по подстроке id
"""

from __future__ import annotations

import asyncio
import sys

import httpx

from bot.services.species import SpeciesCatalog

GBIF_URL = "https://api.gbif.org/v1/occurrence/search"
HEADERS = {"User-Agent": "antflight-bot (species DB check)"}

# Ниже этого числа находок помесячное распределение — шум, а не фенология.
MIN_RECORDS = 40
# Какую долю находок считаем «ядром сезона».
CORE_SHARE = 0.85
# Месяц с такой долей от пикового считаем краем сезона, а не случайностью.
EDGE_SHARE = 0.05

MONTHS = ("янв", "фев", "мар", "апр", "май", "июн",
          "июл", "авг", "сен", "окт", "ноя", "дек")


def search_name(name_sci: str) -> str:
    """«Pheidole spp.» → «Pheidole»: GBIF не знает такого вида, но знает род."""
    return name_sci.replace(" spp.", "").strip()


def bbox_of(species) -> tuple[float, float, float, float] | None:
    """Общая рамка по всем ареалам вида."""
    boxes = [r.bbox for r in species.regions if r.bbox]
    if not boxes:
        return None
    return (
        min(b[0] for b in boxes), min(b[1] for b in boxes),
        max(b[2] for b in boxes), max(b[3] for b in boxes),
    )


async def month_histogram(
    client: httpx.AsyncClient, name: str, bbox: tuple[float, float, float, float]
) -> tuple[int, dict[int, int]]:
    lat_min, lon_min, lat_max, lon_max = bbox
    response = await client.get(
        GBIF_URL,
        params={
            "scientificName": name,
            "decimalLatitude": f"{lat_min},{lat_max}",
            "decimalLongitude": f"{lon_min},{lon_max}",
            "facet": "month",
            "facetLimit": 12,
            "limit": 0,
        },
        timeout=40,
        headers=HEADERS,
    )
    response.raise_for_status()
    payload = response.json()

    counts = {
        int(c["name"]): c["count"]
        for f in payload.get("facets", [])
        for c in f.get("counts", [])
        if c["name"].isdigit()
    }
    return payload.get("count", 0), counts


def core_season(counts: dict[int, int]) -> set[int]:
    """Месяцы, где находок заметно больше шумового уровня."""
    if not counts:
        return set()
    peak = max(counts.values())
    return {m for m, n in counts.items() if n >= peak * EDGE_SHARE}


def sparkline(counts: dict[int, int], declared: set[int]) -> str:
    """Гистограмма по месяцам. Заглавные буквы — месяцы, объявленные в базе."""
    peak = max(counts.values()) if counts else 1
    bars = " ▁▂▃▄▅▆▇█"
    out = []
    for m in range(1, 13):
        level = bars[min(8, int(round(counts.get(m, 0) / peak * 8)))]
        out.append(level if m not in declared else f"\033[1;32m{level}\033[0m")
    return "".join(out)


async def check(catalog: SpeciesCatalog, pattern: str | None) -> None:
    species = [s for s in catalog.all if s.flies]
    if pattern:
        species = [s for s in species if pattern.lower() in s.id.lower()]

    print(f"Сверяю {len(species)} видов с GBIF.\n")
    print(f"{'вид':<28} {'находок':>7}  {''.join(m[0].upper() for m in MONTHS)}  замечания")
    print("-" * 92)

    problems: list[str] = []
    async with httpx.AsyncClient() as client:
        for s in species:
            bbox = bbox_of(s)
            if bbox is None:
                continue
            try:
                total, counts = await month_histogram(client, search_name(s.name_sci), bbox)
            except Exception as exc:  # noqa: BLE001 — инструмент, а не рантайм
                print(f"{s.id:<28} {'—':>7}  {type(exc).__name__}")
                continue

            declared = set(s.months)
            note = ""
            if total < MIN_RECORDS:
                note = f"мало данных ({total}), не проверяемо"
            else:
                core = core_season(counts)
                outside = sorted(declared - core)
                missed = sorted(core - declared)
                if outside:
                    note = f"объявлено, но находок почти нет: {', '.join(MONTHS[m-1] for m in outside)}"
                    problems.append(f"{s.id}: лишние месяцы {outside}")
                elif missed and len(missed) <= 3:
                    note = f"находки есть и в {', '.join(MONTHS[m-1] for m in missed)}"

            print(f"{s.id:<28} {total:>7}  {sparkline(counts, declared)}  {note}")
            await asyncio.sleep(0.4)

    print()
    if problems:
        print(f"Требуют внимания: {len(problems)}")
        for p in problems:
            print(f"  {p}")
    else:
        print("Явных расхождений по границам сезона нет.")
    print("\nЗелёным — месяцы, объявленные в species.yaml.")
    print("Высота столбика — все находки вида, в основном рабочие, а не лёт.")


if __name__ == "__main__":
    asyncio.run(check(SpeciesCatalog(), sys.argv[1] if len(sys.argv) > 1 else None))
