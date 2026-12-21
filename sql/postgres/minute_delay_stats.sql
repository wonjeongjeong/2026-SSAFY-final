-- Additive migration: keep original delays and hourly delay_stats untouched.
CREATE TABLE IF NOT EXISTS delay_stats_minute (
    stat_date DATE NOT NULL,
    window_days SMALLINT NOT NULL,
    line TEXT NOT NULL,
    station_name TEXT NOT NULL,
    direction TEXT NOT NULL,
    dow TEXT NOT NULL,
    hour SMALLINT NOT NULL CHECK (hour BETWEEN 0 AND 23),
    minute SMALLINT NOT NULL CHECK (minute BETWEEN 0 AND 59),
    mean_seconds DOUBLE PRECISION NOT NULL,
    p50_seconds DOUBLE PRECISION NOT NULL,
    p90_seconds DOUBLE PRECISION NOT NULL,
    p95_seconds DOUBLE PRECISION NOT NULL,
    samples INTEGER NOT NULL,
    computed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (stat_date, window_days, line, station_name, direction, dow, hour, minute)
);
