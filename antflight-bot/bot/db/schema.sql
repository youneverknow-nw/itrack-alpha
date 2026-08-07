-- Схема antflight-bot. Накатывается идемпотентно при старте.

CREATE TABLE IF NOT EXISTS users (
  tg_id           INTEGER PRIMARY KEY,
  lat             REAL,
  lon             REAL,
  place_name      TEXT,
  country_code    TEXT,
  timezone        TEXT,
  habitat         TEXT,            -- биотоп вокруг точки, см. HABITATS
  habitat_auto    INTEGER NOT NULL DEFAULT 0,  -- 1 = определён по карте, 0 = выбран руками
  daily_enabled   INTEGER NOT NULL DEFAULT 0,
  daily_time      TEXT    NOT NULL DEFAULT '08:00',
  alerts_enabled  INTEGER NOT NULL DEFAULT 1,
  created_at      TEXT NOT NULL
);

-- Пользовательская правка порогов вида через /profile.
CREATE TABLE IF NOT EXISTS overrides (
  tg_id       INTEGER NOT NULL,
  species_id  TEXT    NOT NULL,
  field       TEXT    NOT NULL,   -- temp_min | vpd_max | soil_moisture_min | wind_max |
                                  -- rain_prev_mm | win_start_min | win_end_min | hour_from | hour_to
  value       REAL    NOT NULL,
  PRIMARY KEY (tg_id, species_id, field)
);

-- Журнал реальных находок.
CREATE TABLE IF NOT EXISTS observations (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  tg_id        INTEGER NOT NULL,
  species_id   TEXT,
  species_free TEXT,              -- если вида нет в базе
  count        INTEGER,
  observed_at  TEXT NOT NULL,     -- ISO, локальное время точки
  lat REAL, lon REAL,
  temp REAL, rh REAL, vpd REAL, wind REAL, pressure REAL,
  pressure_delta_12h REAL,
  soil_moisture REAL,
  rain_prev_30h REAL,             -- пишем и его: soil_moisture бывает null
  score INTEGER,                  -- что бот предсказывал на этот час
  note TEXT
);

CREATE INDEX IF NOT EXISTS idx_observations_user ON observations (tg_id, observed_at);

-- Антидребезг внеплановых пушей: одна пара (день, вид) алертится ровно раз.
CREATE TABLE IF NOT EXISTS sent_alerts (
  tg_id      INTEGER NOT NULL,
  day        TEXT    NOT NULL,
  species_id TEXT    NOT NULL,
  sent_at    TEXT    NOT NULL,
  PRIMARY KEY (tg_id, day, species_id)
);

-- Рефрактерный период. loc_key округляет до 0.1° (~11 км) намеренно шире, чем
-- кэш погоды (0.01°): отлетавшая колония — свойство региональной популяции,
-- и её не должно сбрасывать, если два кипера в одном городе завели бота на
-- разные координаты.
CREATE TABLE IF NOT EXISTS flight_events (
  loc_key     TEXT NOT NULL,   -- round(lat,1) || '_' || round(lon,1)
  species_id  TEXT NOT NULL,
  event_date  TEXT NOT NULL,   -- локальная дата точки, ISO YYYY-MM-DD
  source      TEXT NOT NULL,   -- 'score' | 'log'
  PRIMARY KEY (loc_key, species_id, event_date)
);

-- Кэш GBIF. Ареалы не меняются, запросы медленные — держим 30 суток.
CREATE TABLE IF NOT EXISTS gbif_cache (
  cell_key    TEXT NOT NULL,   -- round(lat,0) || '_' || round(lon,0)
  species_id  TEXT NOT NULL,
  count       INTEGER NOT NULL,
  checked_at  TEXT NOT NULL,
  PRIMARY KEY (cell_key, species_id)
);

-- Есть ли водоём рядом с точкой. Данные OSM меняются медленно, держим полгода.
CREATE TABLE IF NOT EXISTS water_cache (
  point_key   TEXT PRIMARY KEY,   -- round(lat,3) || '_' || round(lon,3), ~110 м
  found       INTEGER NOT NULL,
  checked_at  TEXT NOT NULL
);

-- Растительный покров вокруг точки по OSM. Меняется медленно, держим полгода.
CREATE TABLE IF NOT EXISTS landcover_cache (
  point_key   TEXT PRIMARY KEY,   -- round(lat,3) || '_' || round(lon,3), ~110 м
  habitat     TEXT NOT NULL,      -- пустая строка = размечать нечем
  water       INTEGER NOT NULL DEFAULT 0,
  checked_at  TEXT NOT NULL
);
