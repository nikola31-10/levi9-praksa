"""Pure transformations from raw bronze rows to the typed silver schema.

Nothing here touches AWS: every function takes and returns plain values or DataFrames, never
mutates its input, and always returns the same output for the same input.

Data quality (DP-7): `to_silver` drops rows with empty, non-numeric or out-of-range values and
removes duplicate deliveries, and reports every dropped row by reason. Contract problems (an
unknown or completely missing column) still raise: they mean the source changed, not one bad row.

Layout: the configuration (bronze input, silver schemas and units, value ranges, time and
partition) comes first, then the functions, roughly in pipeline order.
"""

import re
from typing import NamedTuple

import pandas as pd

from quality import QualityReport, drop_invalid, empty_values, non_numeric, out_of_range

# --- Bronze input ----------------------------------------------------------------------------

# Firehose file names: levi9-hack9-<dataset>-firehose-<n>-YYYY-MM-DD-HH-MM-SS-<uuid>; the timestamp
# is the delivery time in UTC (not the measurement time).
_DELIVERY_TIME = re.compile(r"-firehose-\d+-(\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2})-[^/]*$")
# Added by the handler from the file name; carried through for deduplication.
DELIVERED_AT = "delivered_at"
# The only null marker in bronze (a Python repr written by the source).
_NULL_TEXT = "None"
# time_date is a fixed UTC+2 wall clock, not Lviv time; silver derives time from time_nano only.
_DROPPED_COLUMNS = {"time_date"}

# --- Silver schema and units -----------------------------------------------------------------

# One entry per column: (bronze column, silver column, kind). The order is the output order.
# Kinds: "str" text, "int" int64, "float" float64, "kmh" float64 converted from m/s.
Schema = tuple[tuple[str, str, str], ...]

_COMMON_SCHEMA: Schema = (
    ("name", "location", "str"),
    ("location_name", "location_name", "str"),
    ("location_latitude", "latitude", "float"),
    ("location_longitude", "longitude", "float"),
    ("time_nano", "time_nano", "int"),
)
# Plantower naming: measurement_pm10Atmo is PM1.0, pm25Atmo is PM2.5 and pm100Atmo is PM10.
_POLLUTION_MEASUREMENTS: Schema = (
    ("measurement_pm10Atmo", "pm1_0", "float"),
    ("measurement_pm25Atmo", "pm2_5", "float"),
    ("measurement_pm100Atmo", "pm10", "float"),
)
_WEATHER_MEASUREMENTS: Schema = (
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
POLLUTION_SCHEMA = _COMMON_SCHEMA + _POLLUTION_MEASUREMENTS
WEATHER_SCHEMA = _COMMON_SCHEMA + _WEATHER_MEASUREMENTS
# The only silver column that may be null: the sensor never reports PM1.0 ("None" in every row).
NULLABLE_COLUMNS = frozenset({"pm1_0"})

MS_TO_KMH = 3.6  # 1 m/s = 3600 m / 1000 m per hour

# --- Value ranges ----------------------------------------------------------------------------

# Inclusive (low, high) limits of values that can physically exist; None = no limit. They are
# deliberately wide (world records, not Lviv-typical values): a row outside them is an error in
# the source, not unusual weather.
_TEMPERATURE_C = (-90.0, 60.0)
# time_nano decides the partition date: a value outside these years would create a partition no
# other source joins (0 -> 1970-01-01), or overflow when converted to Lviv time (year 2262+).
# Fixed bounds keep the function pure; the real data is from 2022.
TIME_NANO_RANGE = (
    pd.Timestamp("2015-01-01", tz="UTC").value,
    pd.Timestamp("2100-01-01", tz="UTC").value,
)
_COMMON_RANGES = {
    "latitude": (-90.0, 90.0),
    "longitude": (-180.0, 180.0),
    "time_nano": TIME_NANO_RANGE,
}
POLLUTION_RANGES = {
    **_COMMON_RANGES,
    # ug/m3; concentrations cannot be negative, and 1000 is far above any reading in the data.
    "pm1_0": (0.0, 1000.0),
    "pm2_5": (0.0, 1000.0),
    "pm10": (0.0, 1000.0),
}
WEATHER_RANGES = {
    **_COMMON_RANGES,
    "temperature": _TEMPERATURE_C,
    "feels_like": _TEMPERATURE_C,
    "dew_point": _TEMPERATURE_C,
    "pressure": (870.0, 1085.0),  # hPa, sea-level pressure records
    "humidity": (0.0, 100.0),  # %
    "clouds": (0.0, 100.0),  # %
    "wind_deg": (0.0, 360.0),
    "wind_speed_kmh": (0.0, None),
    "wind_gust_kmh": (0.0, None),
}

# --- Time, deduplication and partition -------------------------------------------------------

# Lviv local time (EET/EEST). The partition date is the local calendar day, the same day the
# Tourist API's for_date refers to, so the gold layer can join on it directly.
LVIV_TIMEZONE = "Europe/Kyiv"
ISO_8601_UTC = "%Y-%m-%dT%H:%M:%SZ"
_TIME_COLUMNS = ["measured_at", "measured_at_iso"]
PARTITION_COLUMN = "date"
# A measurement is identified by the sensor location and its time.
MEASUREMENT_KEY = ["location", "time_nano"]

# --- Datasets --------------------------------------------------------------------------------


class _Dataset(NamedTuple):
    schema: Schema
    ranges: dict
    columns: list[str]  # silver column order


def _silver_columns(measurements: Schema) -> list[str]:
    """Identity and time_nano, the time columns, the measurements, and the partition last."""
    identity = [target for _, target, _ in _COMMON_SCHEMA]
    values = [target for _, target, _ in measurements]
    return identity + _TIME_COLUMNS + values + [PARTITION_COLUMN]


_DATASETS = {
    "pollution": _Dataset(
        POLLUTION_SCHEMA, POLLUTION_RANGES, _silver_columns(_POLLUTION_MEASUREMENTS)
    ),
    "weather": _Dataset(WEATHER_SCHEMA, WEATHER_RANGES, _silver_columns(_WEATHER_MEASUREMENTS)),
}

# --- Functions -------------------------------------------------------------------------------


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


def _check_columns(raw: pd.DataFrame, schema: Schema) -> None:
    expected = {source for source, _, _ in schema}
    missing = sorted(expected - set(raw.columns))
    unexpected = sorted(set(raw.columns) - expected - _DROPPED_COLUMNS - {DELIVERED_AT})
    if missing or unexpected:
        # Schema drift must stop the run instead of writing a half-empty silver table.
        raise ValueError(f"Unexpected bronze schema: missing={missing}, unexpected={unexpected}")


def _non_numeric_rows(raw: pd.DataFrame, schema: Schema) -> pd.Series:
    """Rows with a numeric column that does not parse (or is not whole for an int column).

    The "None" marker of a nullable column is a missing value, not a bad number.
    """
    bad = pd.Series(False, index=raw.index)
    for source, target, kind in schema:
        if kind == "str":
            continue
        values = raw[[source]]
        if target in NULLABLE_COLUMNS:
            values = values[raw[source] != _NULL_TEXT]
        column_bad = non_numeric(values, [source], integer=kind == "int")
        bad |= column_bad.reindex(raw.index, fill_value=False)
    return bad


def cast_pollution(raw: pd.DataFrame) -> pd.DataFrame:
    """Rename and type raw pollution text columns; "None" becomes a missing value."""
    return _cast(raw, POLLUTION_SCHEMA)


def cast_weather(raw: pd.DataFrame) -> pd.DataFrame:
    """Rename and type raw weather text columns; wind speed and gust are converted to km/h."""
    return _cast(raw, WEATHER_SCHEMA)


def _cast(raw: pd.DataFrame, schema: Schema) -> pd.DataFrame:
    _check_columns(raw, schema)
    typed = {
        target: _convert(raw[source], source, kind, nullable=target in NULLABLE_COLUMNS)
        for source, target, kind in schema
    }
    if DELIVERED_AT in raw.columns:
        typed[DELIVERED_AT] = raw[DELIVERED_AT]
    return pd.DataFrame(typed, index=raw.index)


def _convert(values: pd.Series, column: str, kind: str, *, nullable: bool) -> pd.Series:
    # to_silver drops bad rows before casting, so anything raised here is a bug or a direct call
    # with bad data: it must fail loudly, never become a silent null in silver.
    # A value missing after pd.concat means the column was absent from some file (per-file schema
    # drift); blank text is no measurement either.
    if (values.isna() | (values.astype("str").str.strip() == "")).any():
        raise ValueError(f"Missing or empty values in bronze column {column!r}")
    if kind == "str":
        return values.astype("str")
    null_marker = (values == _NULL_TEXT) if nullable else pd.Series(False, index=values.index)
    try:
        numbers = pd.to_numeric(values.mask(null_marker), errors="raise")
    except (ValueError, TypeError) as error:
        raise ValueError(f"Non-numeric value in bronze column {column!r}: {error}") from error
    # Only the "None" marker of a nullable column may become null; text such as "nan" parses to
    # NaN and is rejected.
    if (numbers.isna() & ~null_marker).any():
        raise ValueError(f"Non-numeric value in bronze column {column!r}")
    if kind == "int":
        return numbers.astype("int64")
    numbers = numbers.astype("float64")
    return ms_to_kmh(numbers) if kind == "kmh" else numbers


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


def to_silver(raw: pd.DataFrame, dataset: str) -> tuple[pd.DataFrame, QualityReport]:
    """Turn raw bronze rows of one dataset into the silver table and its quality report.

    Order: check the columns (raise on schema drift), drop rows with empty or non-numeric values,
    cast types, drop out-of-range rows, keep the latest delivery per measurement (the others are
    counted as duplicates), then derive the time columns. Each dropped row is counted once.
    The table may be empty if every row was bad; the caller decides what to do with that.
    """
    if dataset not in _DATASETS:
        raise ValueError(f"Unknown dataset {dataset!r}; expected one of {sorted(_DATASETS)}")
    schema, ranges, columns = _DATASETS[dataset]
    _check_columns(raw, schema)

    required = [source for source, target, _ in schema if target not in NULLABLE_COLUMNS]
    valid_text, dropped_text = drop_invalid(
        raw,
        [
            ("empty", lambda df: empty_values(df, required, null_text=_NULL_TEXT)),
            ("non_numeric", lambda df: _non_numeric_rows(df, schema)),
        ],
    )
    in_range, dropped_range = drop_invalid(
        _cast(valid_text, schema), [("out_of_range", lambda df: out_of_range(df, ranges))]
    )
    unique = keep_latest_delivery(in_range)
    dropped = {**dropped_text, **dropped_range}
    if len(unique) < len(in_range):
        dropped["duplicate"] = len(in_range) - len(unique)

    table = add_time_columns(unique)[columns]
    return table, QualityReport(rows_in=len(raw), rows_out=len(table), dropped=dropped)
