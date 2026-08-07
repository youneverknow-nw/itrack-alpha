"""Мост в Home Assistant. Импортируется только при MQTT_ENABLED=true.

Публикует лучший скор ближайших суток после каждого пересчёта плюс
discovery-конфиг, чтобы сенсоры подхватились в HA сами.
"""

from __future__ import annotations

import json
import logging

import aiomqtt

from bot.config import Settings
from bot.services.forecast import Forecaster, PointForecast

log = logging.getLogger(__name__)

DISCOVERY_PREFIX = "homeassistant"
TOPIC_ROOT = "antflight"


class MqttBridge:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._announced: set[str] = set()

    def wrap(self, forecaster: Forecaster) -> Forecaster:
        """Оборачивает Forecaster, не трогая его код: публикация — побочный
        эффект интеграции, а не часть прогноза."""
        original = forecaster.for_point

        async def for_point(*args, **kwargs) -> PointForecast:
            forecast = await original(*args, **kwargs)
            tg_id = kwargs.get("tg_id")
            if tg_id is not None:
                await self._publish(str(tg_id), forecast)
            return forecast

        forecaster.for_point = for_point  # type: ignore[method-assign]
        return forecaster

    async def _publish(self, user: str, forecast: PointForecast) -> None:
        leader = forecast.selection.scored[0] if forecast.selection.scored else None
        if leader is None or leader.best.best is None:
            return

        try:
            async with aiomqtt.Client(
                hostname=self._settings.mqtt_host,
                port=self._settings.mqtt_port,
                username=self._settings.mqtt_user or None,
                password=self._settings.mqtt_password or None,
            ) as client:
                if user not in self._announced:
                    await self._announce(client, user)
                    self._announced.add(user)

                await client.publish(f"{TOPIC_ROOT}/{user}/score", str(leader.score), retain=True)
                await client.publish(
                    f"{TOPIC_ROOT}/{user}/species", leader.species.id, retain=True
                )
                await client.publish(
                    f"{TOPIC_ROOT}/{user}/window", leader.best.best.time, retain=True
                )
        except aiomqtt.MqttError as exc:
            # Home Assistant — приятное дополнение, а не условие работы бота.
            log.warning("MQTT недоступен, сводку это не задело: %s", exc)

    async def _announce(self, client: aiomqtt.Client, user: str) -> None:
        sensors = {
            "score": {"name": "Лёт: скор", "unit_of_measurement": "%", "icon": "mdi:ant"},
            "species": {"name": "Лёт: вид", "icon": "mdi:ant-outline"},
            "window": {"name": "Лёт: лучший час", "device_class": "timestamp"},
        }
        for key, extra in sensors.items():
            await client.publish(
                f"{DISCOVERY_PREFIX}/sensor/{TOPIC_ROOT}_{user}_{key}/config",
                json.dumps(
                    {
                        "state_topic": f"{TOPIC_ROOT}/{user}/{key}",
                        "unique_id": f"{TOPIC_ROOT}_{user}_{key}",
                        "device": {
                            "identifiers": [f"{TOPIC_ROOT}_{user}"],
                            "name": "Antflight",
                            "manufacturer": "antflight-bot",
                        },
                        **extra,
                    },
                    ensure_ascii=False,
                ),
                retain=True,
            )
