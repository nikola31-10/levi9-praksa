"""Pure transformations from raw bronze rows to the typed silver schema.

Nothing here touches AWS: every function takes and returns plain values or DataFrames, never
mutates its input, and always returns the same output for the same input.
"""

import re

import pandas as pd

MS_TO_KMH = 3.6  # 1 m/s = 3600 m / 1000 m per hour

# Firehose file names: levi9-hack9-<dataset>-firehose-<n>-YYYY-MM-DD-HH-MM-SS-<uuid>; the timestamp
# is the delivery time in UTC (not the measurement time).
_DELIVERY_TIME = re.compile(r"-firehose-\d+-(\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2})-[^/]*$")


def ms_to_kmh(speed: pd.Series) -> pd.Series:
    """Convert speeds from m/s to km/h; missing values stay missing."""
    return speed * MS_TO_KMH


def parse_delivery_time(key: str) -> pd.Timestamp:
    """Return the UTC delivery time encoded in a Firehose file name (the last part of the key).

    Raises ValueError for any other name: ordering duplicates by a guessed time would silently
    keep the wrong row.
    """
    match = _DELIVERY_TIME.search(key)
    if match is None:
        raise ValueError(f"No Firehose delivery time in file name: {key!r}")
    return pd.to_datetime(match.group(1), format="%Y-%m-%d-%H-%M-%S", utc=True)


# Silver schema per dataset: (bronze column, silver column, kind). The order is the output order.
# Kinds: "str" text, "int" int64, "float" float64, "kmh" float64 converted from m/s.
# Plantower naming: measurement_pm10Atmo is PM1.0, pm25Atmo is PM2.5 and pm100Atmo is PM10.
_COMMON_SCHEMA = (
    ("name", "location", "str"),
    ("location_name", "location_name", "str"),
    ("location_latitude", "latitude", "float"),
    ("location_longitude", "longitude", "float"),
    ("time_nano", "time_nano", "int"),
)
POLLUTION_SCHEMA = _COMMON_SCHEMA + (
    ("measurement_pm10Atmo", "pm1_0", "float"),
    ("measurement_pm25Atmo", "pm2_5", "float"),
    ("measurement_pm100Atmo", "pm10", "float"),
)
WEATHER_SCHEMA = _COMMON_SCHEMA + (
    ("weather_temperature", "temperature", "float"),
    ("weather_feelsLike", "feels_like", "float"),
    ("weather_pressure", "pressure", "int"),
    ("weather_humidity", "humidity", "int"),
    ("weather_dewPoint", "dew_point", "float"),
    ("weather_clouds", "clouds", "int"),
    ("weather_windSpeed", "wind_speed_kmh", "kmh"),
    ("weather_windDeg", "wind_deg", "int"),
    ("weather_windGust", "wind_gust_kmh", "kmh"),
)
# time_date is a fixed UTC+2 wall clock, not Lviv time; silver derives time from time_nano only.
_DROPPED_COLUMNS = {"time_date"}
# Added by the handler from the file name; carried through for deduplication.
DELIVERED_AT = "delivered_at"
# The only null marker in bronze (a Python repr written by the source).
_NULL_TEXT = "None"


def cast_pollution(raw: pd.DataFrame) -> pd.DataFrame:
    """Rename and type raw pollution text columns; "None" becomes a missing value."""
    return _cast(raw, POLLUTION_SCHEMA)


def cast_weather(raw: pd.DataFrame) -> pd.DataFrame:
    """Rename and type raw weather text columns; wind speed and gust are converted to km/h."""
    return _cast(raw, WEATHER_SCHEMA)


def _cast(raw: pd.DataFrame, schema: tuple[tuple[str, str, str], ...]) -> pd.DataFrame:
    expected = {source for source, _, _ in schema}
    missing = sorted(expected - set(raw.columns))
    unexpected = sorted(set(raw.columns) - expected - _DROPPED_COLUMNS - {DELIVERED_AT})
    if missing or unexpected:
        # Schema drift must stop the run instead of writing a half-empty silver table.
        raise ValueError(f"Unexpected bronze schema: missing={missing}, unexpected={unexpected}")

    typed = {target: _convert(raw[source], source, kind) for source, target, kind in schema}
    if DELIVERED_AT in raw.columns:
        typed[DELIVERED_AT] = raw[DELIVERED_AT]
    return pd.DataFrame(typed, index=raw.index)


def _convert(values: pd.Series, column: str, kind: str) -> pd.Series:
    # A value missing after pd.concat means the column was absent from some file (per-file schema
    # drift); blank text is no measurement either. Neither may silently become null in silver.
    if (values.isna() | (values.astype("str").str.strip() == "")).any():
        raise ValueError(f"Missing or empty values in bronze column {column!r}")
    if kind == "str":
        return values.astype("str")
    try:
        numbers = pd.to_numeric(values.mask(values == _NULL_TEXT), errors="raise")
    except (ValueError, TypeError) as error:
        raise ValueError(f"Non-numeric value in bronze column {column!r}: {error}") from error
    # Only the "None" marker may become null; text such as "nan" parses to NaN and is rejected.
    if (numbers.isna() & (values != _NULL_TEXT)).any():
        raise ValueError(f"Non-numeric value in bronze column {column!r}")
    if kind == "int":
        return numbers.astype("int64")
    numbers = numbers.astype("float64")
    return ms_to_kmh(numbers) if kind == "kmh" else numbers


# Lviv local time (EET/EEST). The partition date is the local calendar day, the same day the
# Tourist API's for_date refers to, so the gold layer can join on it directly.
LVIV_TIMEZONE = "Europe/Kyiv"
ISO_8601_UTC = "%Y-%m-%dT%H:%M:%SZ"


def add_time_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Add time columns derived from time_nano (epoch ns, UTC), the only reliable timestamp.

    measured_at      tz-aware UTC timestamp (a real timestamp type in Parquet/Athena)
    measured_at_iso  ISO 8601 text in UTC, e.g. 2022-04-01T00:07:00Z
    date             Lviv local calendar date, YYYY-MM-DD (the partition value)
    """
    measured_at = pd.to_datetime(df["time_nano"], unit="ns", utc=True)
    return df.assign(
        measured_at=measured_at,
        measured_at_iso=measured_at.dt.strftime(ISO_8601_UTC),
        date=measured_at.dt.tz_convert(LVIV_TIMEZONE).dt.strftime("%Y-%m-%d"),
    )


# A measurement is identified by the sensor location and its time.
MEASUREMENT_KEY = ["location", "time_nano"]


def keep_latest_delivery(df: pd.DataFrame) -> pd.DataFrame:
    """Keep one row per measurement: the one from the latest Firehose delivery.

    Every hour arrives in two files. Pollution pairs are identical; weather pairs differ, and the
    later delivery is kept (agreed rule, docs/data-profile.md). Rows come back sorted by time,
    then location, with a fresh index; the technical delivered_at column is dropped.
    """
    # Stable sort, so equal delivery times keep their input order and the result is deterministic.
    latest = df.sort_values(DELIVERED_AT, kind="stable").drop_duplicates(
        MEASUREMENT_KEY, keep="last"
    )
    return (
        latest.drop(columns=[DELIVERED_AT])
        .sort_values(["time_nano", "location"], kind="stable")
        .reset_index(drop=True)
    )


_SCHEMAS = {"pollution": POLLUTION_SCHEMA, "weather": WEATHER_SCHEMA}
_TIME_COLUMNS = ["measured_at", "measured_at_iso"]
PARTITION_COLUMN = "date"


def to_silver(raw: pd.DataFrame, dataset: str) -> pd.DataFrame:
    """Turn raw bronze rows of one dataset into the silver table.

    Order: cast types, keep the latest delivery per measurement, then derive the time columns.
    Columns: identity and time_nano, the time columns, the measurements, and the partition last.
    """
    if dataset not in _SCHEMAS:
        raise ValueError(f"Unknown dataset {dataset!r}; expected one of {sorted(_SCHEMAS)}")
    schema = _SCHEMAS[dataset]

    silver = add_time_columns(keep_latest_delivery(_cast(raw, schema)))

    identity = [target for _, target, _ in _COMMON_SCHEMA]
    measurements = [target for _, target, _ in schema[len(_COMMON_SCHEMA) :]]
    return silver[identity + _TIME_COLUMNS + measurements + [PARTITION_COLUMN]]
