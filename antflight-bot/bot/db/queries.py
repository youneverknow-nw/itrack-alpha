"""Доступ к SQLite. Чистый SQL, без ORM.

Одно соединение на процесс: бот однопроцессный, а SQLite при нескольких
писателях начинает отдавать «database is locked». WAL включён, чтобы часовой
джоб не блокировал ответы на команды.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from pathlib import Path

import aiosqlite

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"

# Округление ключа региона для рефрактерного периода: 0.1° ≈ 11 км.
LOC_PRECISION = 1
# Округление ячейки GBIF: 1° ≈ 110 км, ровно радиус запроса к API.
GBIF_CELL_PRECISION = 0
GBIF_TTL_DAYS = 30

# Вода ищется в радиусе 500 м, поэтому ключ мельче остальных: 0.001° ≈ 110 м.
WATER_PRECISION = 3
WATER_TTL_DAYS = 180

SOURCE_SCORE = "score"
SOURCE_LOG = "log"

# Колонки, добавленные после первого релиза. Проверяются на каждом старте:
# (таблица, имя колонки, DDL для ALTER TABLE).
MIGRATIONS = (
    ("users", "habitat", "habitat TEXT"),
    ("users", "habitat_auto", "habitat_auto INTEGER NOT NULL DEFAULT 0"),
    ("landcover_cache", "water", "water INTEGER NOT NULL DEFAULT 0"),
)


def loc_key(lat: float, lon: float) -> str:
    return f"{round(lat, LOC_PRECISION)}_{round(lon, LOC_PRECISION)}"


def gbif_cell_key(lat: float, lon: float) -> str:
    return f"{round(lat, GBIF_CELL_PRECISION)}_{round(lon, GBIF_CELL_PRECISION)}"


def water_key(lat: float, lon: float) -> str:
    return f"{round(lat, WATER_PRECISION)}_{round(lon, WATER_PRECISION)}"


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# Строки таблиц
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class User:
    tg_id: int
    lat: float | None = None
    lon: float | None = None
    place_name: str | None = None
    country_code: str | None = None
    timezone: str | None = None
    habitat: str | None = None
    # Биотоп определён по карте, а не выбран руками. Ручной выбор auto-детект
    # не перетирает: человек на месте видит больше, чем OSM.
    habitat_auto: bool = False
    daily_enabled: bool = False
    daily_time: str = "08:00"
    alerts_enabled: bool = True
    created_at: str = ""

    @property
    def has_location(self) -> bool:
        return self.lat is not None and self.lon is not None

    @property
    def loc_key(self) -> str:
        if not self.has_location:
            raise ValueError(f"у пользователя {self.tg_id} не задана точка")
        return loc_key(self.lat, self.lon)

    @classmethod
    def from_row(cls, row: aiosqlite.Row) -> "User":
        return cls(
            tg_id=row["tg_id"],
            lat=row["lat"],
            lon=row["lon"],
            place_name=row["place_name"],
            country_code=row["country_code"],
            timezone=row["timezone"],
            habitat=row["habitat"],
            habitat_auto=bool(row["habitat_auto"]),
            daily_enabled=bool(row["daily_enabled"]),
            daily_time=row["daily_time"],
            alerts_enabled=bool(row["alerts_enabled"]),
            created_at=row["created_at"],
        )


@dataclass(frozen=True)
class Observation:
    id: int
    tg_id: int
    species_id: str | None
    species_free: str | None
    count: int | None
    observed_at: str
    lat: float | None = None
    lon: float | None = None
    temp: float | None = None
    rh: float | None = None
    vpd: float | None = None
    wind: float | None = None
    pressure: float | None = None
    pressure_delta_12h: float | None = None
    soil_moisture: float | None = None
    rain_prev_30h: float | None = None
    score: int | None = None
    note: str | None = None

    @property
    def species_label(self) -> str:
        return self.species_id or self.species_free or "?"

    @classmethod
    def from_row(cls, row: aiosqlite.Row) -> "Observation":
        return cls(**{k: row[k] for k in row.keys()})


# --------------------------------------------------------------------------- #
# Соединение
# --------------------------------------------------------------------------- #


class Database:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._conn: aiosqlite.Connection | None = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database.connect() не вызывался")
        return self._conn

    async def connect(self) -> "Database":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        # WAL: читатели не ждут писателя. Часовой джоб пишет sent_alerts ровно
        # тогда, когда пользователи жмут /ready.
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA foreign_keys=ON")
        await self._conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        await self._migrate()
        await self._conn.commit()
        return self

    async def _migrate(self) -> None:
        """Догоняет схему на уже существующей базе.

        CREATE TABLE IF NOT EXISTS новые колонки не добавляет: у того, кто
        поднял бота неделю назад, таблица останется старой и запрос упадёт
        на несуществующем поле. Поэтому сверяемся с PRAGMA и доливаем.
        """
        for table, column, ddl in MIGRATIONS:
            async with self.conn.execute(f"PRAGMA table_info({table})") as cur:
                existing = {row["name"] async for row in cur}
            if column not in existing:
                await self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def __aenter__(self) -> "Database":
        return await self.connect()

    async def __aexit__(self, *exc_info) -> None:
        await self.close()

    # ----------------------------------------------------------------- users --

    async def ensure_user(self, tg_id: int) -> User:
        await self.conn.execute(
            "INSERT INTO users (tg_id, created_at) VALUES (?, ?) ON CONFLICT(tg_id) DO NOTHING",
            (tg_id, utc_now_iso()),
        )
        await self.conn.commit()
        user = await self.get_user(tg_id)
        assert user is not None  # только что вставили
        return user

    async def get_user(self, tg_id: int) -> User | None:
        async with self.conn.execute("SELECT * FROM users WHERE tg_id = ?", (tg_id,)) as cur:
            row = await cur.fetchone()
        return User.from_row(row) if row else None

    async def set_location(
        self,
        tg_id: int,
        lat: float,
        lon: float,
        place_name: str,
        country_code: str | None = None,
        timezone: str | None = None,
    ) -> None:
        await self.ensure_user(tg_id)
        await self.conn.execute(
            """UPDATE users
                  SET lat = ?, lon = ?, place_name = ?, country_code = ?, timezone = ?
                WHERE tg_id = ?""",
            (lat, lon, place_name, country_code, timezone, tg_id),
        )
        await self.conn.commit()

    async def set_daily(self, tg_id: int, enabled: bool, daily_time: str | None = None) -> None:
        await self.ensure_user(tg_id)
        if daily_time is None:
            await self.conn.execute(
                "UPDATE users SET daily_enabled = ? WHERE tg_id = ?", (int(enabled), tg_id)
            )
        else:
            await self.conn.execute(
                "UPDATE users SET daily_enabled = ?, daily_time = ? WHERE tg_id = ?",
                (int(enabled), daily_time, tg_id),
            )
        await self.conn.commit()

    async def set_habitat(
        self, tg_id: int, habitat: str | None, *, auto: bool = False
    ) -> None:
        await self.ensure_user(tg_id)
        await self.conn.execute(
            "UPDATE users SET habitat = ?, habitat_auto = ? WHERE tg_id = ?",
            (habitat, int(auto), tg_id),
        )
        await self.conn.commit()

    async def set_alerts(self, tg_id: int, enabled: bool) -> None:
        await self.ensure_user(tg_id)
        await self.conn.execute(
            "UPDATE users SET alerts_enabled = ? WHERE tg_id = ?", (int(enabled), tg_id)
        )
        await self.conn.commit()

    async def daily_subscribers(self) -> list[User]:
        return await self._users_where("daily_enabled = 1 AND lat IS NOT NULL")

    async def alert_subscribers(self) -> list[User]:
        return await self._users_where("alerts_enabled = 1 AND lat IS NOT NULL")

    async def _users_where(self, condition: str) -> list[User]:
        async with self.conn.execute(f"SELECT * FROM users WHERE {condition}") as cur:
            return [User.from_row(row) async for row in cur]

    # ------------------------------------------------------------- overrides --

    async def overrides_for(self, tg_id: int, species_id: str) -> dict[str, float]:
        async with self.conn.execute(
            "SELECT field, value FROM overrides WHERE tg_id = ? AND species_id = ?",
            (tg_id, species_id),
        ) as cur:
            return {row["field"]: row["value"] async for row in cur}

    async def all_overrides(self, tg_id: int) -> dict[str, dict[str, float]]:
        result: dict[str, dict[str, float]] = {}
        async with self.conn.execute(
            "SELECT species_id, field, value FROM overrides WHERE tg_id = ?", (tg_id,)
        ) as cur:
            async for row in cur:
                result.setdefault(row["species_id"], {})[row["field"]] = row["value"]
        return result

    async def set_override(self, tg_id: int, species_id: str, field: str, value: float) -> None:
        await self.conn.execute(
            """INSERT INTO overrides (tg_id, species_id, field, value) VALUES (?, ?, ?, ?)
               ON CONFLICT(tg_id, species_id, field) DO UPDATE SET value = excluded.value""",
            (tg_id, species_id, field, value),
        )
        await self.conn.commit()

    async def clear_overrides(self, tg_id: int, species_id: str) -> None:
        await self.conn.execute(
            "DELETE FROM overrides WHERE tg_id = ? AND species_id = ?", (tg_id, species_id)
        )
        await self.conn.commit()

    # ---------------------------------------------------------- observations --

    async def add_observation(self, **fields) -> int:
        columns = ", ".join(fields)
        placeholders = ", ".join("?" for _ in fields)
        cur = await self.conn.execute(
            f"INSERT INTO observations ({columns}) VALUES ({placeholders})",
            tuple(fields.values()),
        )
        await self.conn.commit()
        return cur.lastrowid

    async def observations(self, tg_id: int, limit: int | None = None) -> list[Observation]:
        sql = "SELECT * FROM observations WHERE tg_id = ? ORDER BY observed_at DESC"
        params: tuple = (tg_id,)
        if limit is not None:
            sql += " LIMIT ?"
            params += (limit,)
        async with self.conn.execute(sql, params) as cur:
            return [Observation.from_row(row) async for row in cur]

    # ----------------------------------------------------------- sent_alerts --

    async def alert_already_sent(self, tg_id: int, day: str, species_id: str) -> bool:
        async with self.conn.execute(
            "SELECT 1 FROM sent_alerts WHERE tg_id = ? AND day = ? AND species_id = ?",
            (tg_id, day, species_id),
        ) as cur:
            return await cur.fetchone() is not None

    async def mark_alert_sent(self, tg_id: int, day: str, species_id: str) -> bool:
        """True — запись создана, False — такая пара уже алертилась.

        Вставка с ON CONFLICT DO NOTHING вместо «проверить и записать»: между
        проверкой и записью успевает влезть параллельный джоб, и пользователь
        получает пуш дважды.
        """
        cur = await self.conn.execute(
            """INSERT INTO sent_alerts (tg_id, day, species_id, sent_at) VALUES (?, ?, ?, ?)
               ON CONFLICT(tg_id, day, species_id) DO NOTHING""",
            (tg_id, day, species_id, utc_now_iso()),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    # --------------------------------------------------------- flight_events --

    async def record_flight_event(
        self, lat: float, lon: float, species_id: str, event_date: str, source: str
    ) -> None:
        await self.conn.execute(
            """INSERT INTO flight_events (loc_key, species_id, event_date, source)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(loc_key, species_id, event_date) DO UPDATE SET source = excluded.source""",
            (loc_key(lat, lon), species_id, event_date, source),
        )
        await self.conn.commit()

    async def days_since_flight(
        self, lat: float, lon: float, species_id: str, today: str
    ) -> float | None:
        """Сколько суток прошло с последнего зафиксированного лёта вида в регионе.

        Считаются только события в прошлом: запись за сегодня появляется в тот
        же час, когда скор впервые пересёк 72, и не должна тут же обнулить
        сама себя множителем 0.4.
        """
        async with self.conn.execute(
            """SELECT MAX(event_date) AS last_date FROM flight_events
                WHERE loc_key = ? AND species_id = ? AND event_date < ?""",
            (loc_key(lat, lon), species_id, today),
        ) as cur:
            row = await cur.fetchone()

        if row is None or row["last_date"] is None:
            return None
        return (dt.date.fromisoformat(today) - dt.date.fromisoformat(row["last_date"])).days

    async def days_since_map(self, lat: float, lon: float, today: str) -> dict[str, float]:
        """Один запрос вместо запроса на каждый вид: в сводке их до десятка."""
        async with self.conn.execute(
            """SELECT species_id, MAX(event_date) AS last_date FROM flight_events
                WHERE loc_key = ? AND event_date < ?
                GROUP BY species_id""",
            (loc_key(lat, lon), today),
        ) as cur:
            rows = await cur.fetchall()

        today_date = dt.date.fromisoformat(today)
        return {
            row["species_id"]: (today_date - dt.date.fromisoformat(row["last_date"])).days
            for row in rows
            if row["last_date"]
        }

    # ------------------------------------------------------------ gbif_cache --

    async def gbif_cached_count(
        self, lat: float, lon: float, species_id: str, ttl_days: int = GBIF_TTL_DAYS
    ) -> int | None:
        async with self.conn.execute(
            "SELECT count, checked_at FROM gbif_cache WHERE cell_key = ? AND species_id = ?",
            (gbif_cell_key(lat, lon), species_id),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None

        checked = dt.datetime.fromisoformat(row["checked_at"])
        if (dt.datetime.now(dt.timezone.utc) - checked).days >= ttl_days:
            return None
        return row["count"]

    # ------------------------------------------------------- landcover_cache --

    async def landcover_cached(self, lat: float, lon: float) -> tuple[str, bool] | None:
        """(биотоп, есть ли вода) или None, если не смотрели или протухло."""
        async with self.conn.execute(
            "SELECT habitat, water, checked_at FROM landcover_cache WHERE point_key = ?",
            (water_key(lat, lon),),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None

        checked = dt.datetime.fromisoformat(row["checked_at"])
        if (dt.datetime.now(dt.timezone.utc) - checked).days >= WATER_TTL_DAYS:
            return None
        return row["habitat"], bool(row["water"])

    async def landcover_store(
        self, lat: float, lon: float, habitat: str, water: bool = False
    ) -> None:
        await self.conn.execute(
            """INSERT INTO landcover_cache (point_key, habitat, water, checked_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(point_key) DO UPDATE
                 SET habitat = excluded.habitat, water = excluded.water,
                     checked_at = excluded.checked_at""",
            (water_key(lat, lon), habitat, int(water), utc_now_iso()),
        )
        await self.conn.commit()

    # ----------------------------------------------------------- water_cache --

    async def water_cached(self, lat: float, lon: float) -> bool | None:
        async with self.conn.execute(
            "SELECT found, checked_at FROM water_cache WHERE point_key = ?",
            (water_key(lat, lon),),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None

        checked = dt.datetime.fromisoformat(row["checked_at"])
        if (dt.datetime.now(dt.timezone.utc) - checked).days >= WATER_TTL_DAYS:
            return None
        return bool(row["found"])

    async def water_store(self, lat: float, lon: float, found: bool) -> None:
        await self.conn.execute(
            """INSERT INTO water_cache (point_key, found, checked_at) VALUES (?, ?, ?)
               ON CONFLICT(point_key) DO UPDATE
                 SET found = excluded.found, checked_at = excluded.checked_at""",
            (water_key(lat, lon), int(found), utc_now_iso()),
        )
        await self.conn.commit()

    async def gbif_store_count(self, lat: float, lon: float, species_id: str, count: int) -> None:
        await self.conn.execute(
            """INSERT INTO gbif_cache (cell_key, species_id, count, checked_at) VALUES (?, ?, ?, ?)
               ON CONFLICT(cell_key, species_id) DO UPDATE
                 SET count = excluded.count, checked_at = excluded.checked_at""",
            (gbif_cell_key(lat, lon), species_id, count, utc_now_iso()),
        )
        await self.conn.commit()
