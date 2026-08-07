"""Тесты планировщика: антидребезг пушей, запись лёта, живучесть обхода."""

from __future__ import annotations

import pytest
import pytest_asyncio
from aiogram.exceptions import TelegramForbiddenError
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from bot.db.queries import Database
from bot.services.alerts import DAILY_JOB_PREFIX, AlertService
from bot.services.forecast import PointForecast
from bot.services.http import ServiceUnavailable
from bot.services.scoring import SCORE_GO, WeatherSeries
from bot.services.species import SpeciesCatalog, select_for_point
from tests.fixtures import HourSpec, open_meteo_payload

TG = 4242
MOSCOW = (55.75, 37.62)
TODAY = "2026-07-16"

FLIGHT_WEEK = [
    HourSpec(temp=19, dew=13, wind=4.0, soil=0.20, pressure=1018),
    HourSpec(temp=22, dew=17, wind=3.0, soil=0.22, pressure=1014),
    HourSpec(temp=26, dew=23, wind=1.5, soil=0.30, pressure=1006),
    HourSpec(temp=16, dew=10, wind=5.5, soil=0.18, pressure=1012),
    HourSpec(temp=15, dew=9, wind=6.0, soil=0.16, pressure=1016),
]
COLD_WEEK = [HourSpec(temp=13, dew=8, wind=6.0, soil=0.09, pressure=1022)] * 5


class FakeBot:
    def __init__(self, error: Exception | None = None) -> None:
        self.sent: list[tuple[int, str]] = []
        self.error = error

    async def send_message(self, tg_id: int, text: str, **kwargs) -> None:
        if self.error is not None:
            raise self.error
        self.sent.append((tg_id, text))


class StubForecaster:
    """Подменяет весь конвейер: тесты здесь про джобы, а не про скоринг."""

    def __init__(self, forecast: PointForecast | Exception) -> None:
        self.result = forecast
        self.calls = 0

    async def for_point(self, lat: float, lon: float, **kwargs) -> PointForecast:
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def make_forecast(days: list[HourSpec], catalog: SpeciesCatalog) -> PointForecast:
    hours = [h for day in days for h in [day] * 24]
    weather = WeatherSeries.from_open_meteo(
        open_meteo_payload(hours, start="2026-07-14T00:00", sunset="21:15")
    )
    selection = select_for_point(
        catalog, weather, lat=MOSCOW[0], lon=MOSCOW[1], since_date=TODAY
    )
    return PointForecast(
        weather=weather,
        selection=selection,
        now_iso=f"{TODAY}T08:00",
        place="Москва",
        lat=MOSCOW[0],
        lon=MOSCOW[1],
    )


@pytest.fixture(scope="module")
def catalog() -> SpeciesCatalog:
    return SpeciesCatalog()


@pytest_asyncio.fixture
async def db(tmp_path):
    async with Database(tmp_path / "alerts.db") as database:
        await database.set_location(TG, *MOSCOW, "Москва", "RU", "Europe/Moscow")
        yield database


@pytest.fixture
def make_service():
    """Планировщик запускается по-настоящему: у незапущенного APScheduler
    задания живут в _pending_jobs, где не работают ни replace_existing,
    ни get_job — тест на таком не поймал бы ни дублей, ни отмены."""
    created: list[AlertService] = []

    def _make(bot, db, forecaster) -> AlertService:
        scheduler = AsyncIOScheduler()
        scheduler.start(paused=True)   # джобы регистрируются, но не срабатывают
        service = AlertService(bot, db, forecaster, scheduler)
        created.append(service)
        return service

    yield _make

    for service in created:
        service._scheduler.shutdown(wait=False)


# --------------------------------------------------------------------------- #
# Часовая проверка
# --------------------------------------------------------------------------- #


async def test_crossing_the_threshold_sends_one_push(db, catalog, make_service):
    bot = FakeBot()
    service = make_service(bot, db, StubForecaster(make_forecast(FLIGHT_WEEK, catalog)))

    await service.hourly_check()

    assert bot.sent
    assert bot.sent[0][0] == TG
    assert "%" in bot.sent[0][1]


async def test_same_pair_is_never_alerted_twice(db, catalog, make_service):
    """Одна пара «день + вид» — ровно один пуш, сколько бы раз джоб ни бежал."""
    bot = FakeBot()
    service = make_service(bot, db, StubForecaster(make_forecast(FLIGHT_WEEK, catalog)))

    await service.hourly_check()
    first = len(bot.sent)
    await service.hourly_check()
    await service.hourly_check()

    assert first > 0
    assert len(bot.sent) == first


async def test_alert_records_the_flight_for_the_refractory_period(db, catalog, make_service):
    """Тот же момент, что пишет sent_alerts, фиксирует лёт: иначе бот обещал бы
    «выходи» три дня подряд там, где лететь уже некому."""
    forecast = make_forecast(FLIGHT_WEEK, catalog)
    service = make_service(FakeBot(), db, StubForecaster(forecast))

    await service.hourly_check()

    async with db.conn.execute("SELECT species_id, source FROM flight_events") as cur:
        rows = await cur.fetchall()

    assert rows
    assert all(row["source"] == "score" for row in rows)
    alerted = {s.species.id for s in forecast.selection.all_scored if s.score >= SCORE_GO}
    assert {row["species_id"] for row in rows} <= alerted


async def test_quiet_week_sends_nothing(db, catalog, make_service):
    bot = FakeBot()
    service = make_service(bot, db, StubForecaster(make_forecast(COLD_WEEK, catalog)))

    await service.hourly_check()

    assert bot.sent == []


async def test_disabled_alerts_are_skipped(db, catalog, make_service):
    await db.set_alerts(TG, False)
    forecaster = StubForecaster(make_forecast(FLIGHT_WEEK, catalog))
    service = make_service(FakeBot(), db, forecaster)

    await service.hourly_check()

    assert forecaster.calls == 0  # даже погоду не дёргали


async def test_users_without_a_location_are_skipped(db, catalog, make_service):
    await db.ensure_user(999)  # алерты включены по умолчанию, точки нет
    forecaster = StubForecaster(make_forecast(FLIGHT_WEEK, catalog))
    service = make_service(FakeBot(), db, forecaster)

    await service.hourly_check()

    assert forecaster.calls == 1  # только тот, у кого есть точка


async def test_weather_outage_does_not_wake_anyone(db, catalog, make_service):
    """Будить человека сообщением «сервис недоступен» посреди дня незачем —
    просто ждём следующего часа."""
    bot = FakeBot()
    service = make_service(bot, db, StubForecaster(ServiceUnavailable("weather")))

    await service.hourly_check()

    assert bot.sent == []


async def test_one_broken_user_does_not_stop_the_sweep(db, catalog, make_service):
    await db.set_location(777, 21.03, 105.85, "Ханой")
    bot = FakeBot()

    class Flaky(StubForecaster):
        async def for_point(self, lat, lon, **kwargs):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("что-то пошло не так")
            return self.result

    service = make_service(bot, db, Flaky(make_forecast(FLIGHT_WEEK, catalog)))
    await service.hourly_check()

    assert bot.sent  # второй пользователь всё равно получил своё


async def test_blocked_user_is_unsubscribed(db, catalog, make_service):
    """Заблокировал бота — снимаем с рассылок, чтобы не долбиться каждый час."""
    bot = FakeBot(error=TelegramForbiddenError(method=None, message="blocked"))
    service = make_service(bot, db, StubForecaster(make_forecast(FLIGHT_WEEK, catalog)))

    await service.hourly_check()
    user = await db.get_user(TG)

    assert user.alerts_enabled is False
    assert user.daily_enabled is False


# --------------------------------------------------------------------------- #
# Утренняя сводка
# --------------------------------------------------------------------------- #


async def test_daily_job_is_created_in_the_point_timezone(db, catalog, make_service):
    await db.set_daily(TG, True, "07:30")
    service = make_service(FakeBot(), db, StubForecaster(make_forecast(FLIGHT_WEEK, catalog)))

    service.schedule_daily(await db.get_user(TG))
    job = service._scheduler.get_job(f"{DAILY_JOB_PREFIX}{TG}")

    assert job is not None
    assert str(job.trigger.timezone) == "Europe/Moscow"
    assert "hour='7'" in str(job.trigger) and "minute='30'" in str(job.trigger)


async def test_rescheduling_replaces_the_job_instead_of_duplicating(db, catalog, make_service):
    service = make_service(FakeBot(), db, StubForecaster(make_forecast(FLIGHT_WEEK, catalog)))

    await db.set_daily(TG, True, "07:30")
    service.schedule_daily(await db.get_user(TG))
    await db.set_daily(TG, True, "09:00")
    service.schedule_daily(await db.get_user(TG))

    jobs = [j for j in service._scheduler.get_jobs() if j.id.startswith(DAILY_JOB_PREFIX)]
    assert len(jobs) == 1
    assert "hour='9'" in str(jobs[0].trigger)


async def test_turning_daily_off_removes_the_job(db, catalog, make_service):
    service = make_service(FakeBot(), db, StubForecaster(make_forecast(FLIGHT_WEEK, catalog)))

    await db.set_daily(TG, True, "07:30")
    service.schedule_daily(await db.get_user(TG))
    await db.set_daily(TG, False)
    service.schedule_daily(await db.get_user(TG))

    assert service._scheduler.get_job(f"{DAILY_JOB_PREFIX}{TG}") is None


async def test_daily_without_location_is_not_scheduled(db, catalog, make_service):
    await db.ensure_user(999)
    await db.set_daily(999, True, "08:00")
    service = make_service(FakeBot(), db, StubForecaster(make_forecast(FLIGHT_WEEK, catalog)))

    service.schedule_daily(await db.get_user(999))

    assert service._scheduler.get_job(f"{DAILY_JOB_PREFIX}999") is None


async def test_daily_send_delivers_the_full_brief(db, catalog, make_service):
    await db.set_daily(TG, True, "08:00")
    bot = FakeBot()
    service = make_service(bot, db, StubForecaster(make_forecast(FLIGHT_WEEK, catalog)))

    await service.send_daily(TG)

    assert len(bot.sent) == 1
    assert "Синоптика" in bot.sent[0][1]


async def test_daily_send_reports_weather_outage_to_the_user(db, catalog, make_service):
    """В отличие от часовой проверки: человек ждёт сводку в назначенное время
    и должен понимать, почему её нет."""
    await db.set_daily(TG, True, "08:00")
    bot = FakeBot()
    service = make_service(bot, db, StubForecaster(ServiceUnavailable("weather")))

    await service.send_daily(TG)

    assert bot.sent == [(TG, "Погода недоступна, попробуй через минуту.")]
