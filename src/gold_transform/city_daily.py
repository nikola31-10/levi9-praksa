"""Build the gold table city_daily (one row = one city, one local day) from the silver tables.

Pure pandas code, no I/O. The inputs are the silver tables of one city, with `date` as the city's
local date (datetime.date; silver already derives it from time_nano in the city's time zone).
Silver also guarantees one row per measured hour (weather keeps the latest delivery), so gold does
not deduplicate again: a repeated measurement is a broken contract and stops the run.
Averages skip empty values; nothing is rounded.
"""

import unicodedata
from datetime import date

import pandas as pd

DATE = "date"
MEASUREMENT = "time_nano"

# The gold contract shared by all cities for DP-13: names, order and Glue types. The handler passes
# it as `dtype` to wr.s3.to_parquet, so the Glue table matches it exactly.
GOLD_SCHEMA = {
    "city": "string",
    "country": "string",
    "station_id": "bigint",
    "date": "date",
    "pm25_avg": "double",
    "pm10_avg": "double",
    "pm25_max": "double",
    "pm25_above_who": "boolean",
    "temperature_avg": "double",
    "humidity_avg": "double",
    "wind_speed_avg": "double",
    "hours_measured": "bigint",
    "is_complete_day": "boolean",
    "tourists": "bigint",
    "exposure_index": "double",
}

WHO_PM25_DAILY_LIMIT = 15.0  # µg/m³, WHO 2021 daily guideline; above = strictly greater
COMPLETE_DAY_MIN_HOURS = 20


def nfc(text: str) -> str:
    """Unicode NFC form, so 'Iași' compares and is stored the same however it was typed."""
    return unicodedata.normalize("NFC", text)


def _require_one_row_per_measurement(df: pd.DataFrame, table: str) -> None:
    """Raise if a measurement appears more than once (it would be counted twice in the averages)."""
    repeated = df[MEASUREMENT].duplicated()
    if repeated.any():
        raise ValueError(
            f"Silver {table} has {int(repeated.sum())} repeated {MEASUREMENT} value(s); "
            "every measurement must be counted once"
        )


def daily_pollution(pollution: pd.DataFrame) -> pd.DataFrame:
    """Per local date: mean PM2.5 and PM10, max PM2.5 and the number of measured hours.

    hours_measured counts unique hourly measurements, also those without a PM value.
    """
    _require_one_row_per_measurement(pollution, "pollution")
    values = pollution.astype({"pm2_5": "float64", "pm10": "float64"})
    daily = values.groupby(DATE, sort=True).agg(
        pm25_avg=("pm2_5", "mean"),
        pm10_avg=("pm10", "mean"),
        pm25_max=("pm2_5", "max"),
        hours_measured=(MEASUREMENT, "nunique"),
    )
    return daily.reset_index()


def daily_weather(weather: pd.DataFrame) -> pd.DataFrame:
    """Per local date: mean temperature (°C), humidity (%) and wind speed (km/h)."""
    _require_one_row_per_measurement(weather, "weather")
    values = weather.astype(
        {"temperature": "float64", "humidity": "float64", "wind_speed_kmh": "float64"}
    )
    daily = values.groupby(DATE, sort=True).agg(
        temperature_avg=("temperature", "mean"),
        humidity_avg=("humidity", "mean"),
        wind_speed_avg=("wind_speed_kmh", "mean"),
    )
    return daily.reset_index()


def daily_tourists(tourist: pd.DataFrame, city: str) -> pd.DataFrame:
    """Per local date: the city's estimated number of tourists (silver keeps all cities)."""
    # na_action="ignore": a row without a city name is simply not ours (it must not crash the run).
    own = tourist[tourist["city"].map(nfc, na_action="ignore") == nfc(city)]
    repeated = own[DATE].duplicated()
    if repeated.any():
        raise ValueError(
            f"Silver tourist has {int(repeated.sum())} repeated date(s) for {city!r}; "
            "expected one count per city and day"
        )
    return pd.DataFrame(
        {DATE: own[DATE].to_list(), "tourists": own["estimated_no_people"].astype("Int64")}
    ).reset_index(drop=True)


def build_city_daily(
    pollution: pd.DataFrame,
    weather: pd.DataFrame,
    tourist: pd.DataFrame,
    *,
    city: str,
    country: str,
    station_id: int,
    date_from: date,
    date_to: date,
) -> pd.DataFrame:
    """One row per local date from date_from to date_to (inclusive), columns as in GOLD_SCHEMA.

    Pollution and weather are aggregated per day separately and joined on date; tourists are added
    by date. Every date of the range gets a row (a date spine), even with no data: then the values
    are null and hours_measured is 0. Dates outside the range are dropped.
    """
    dates = pd.date_range(date_from, date_to, freq="D").date
    if len(dates) == 0:
        raise ValueError(f"Empty date range: {date_from} – {date_to}")

    table = (
        pd.DataFrame({DATE: dates})
        .merge(daily_pollution(pollution), on=DATE, how="left")
        .merge(daily_weather(weather), on=DATE, how="left")
        .merge(daily_tourists(tourist, city), on=DATE, how="left")
    )

    hours = table["hours_measured"].fillna(0).astype("int64")
    pm25_avg = table["pm25_avg"].astype("float64")
    tourists = table["tourists"].astype("Int64")
    table = table.assign(
        city=nfc(city),
        country=country,
        station_id=int(station_id),
        hours_measured=hours,
        is_complete_day=hours >= COMPLETE_DAY_MIN_HOURS,
        # Unknown average → unknown flag (NULL), not "below the limit".
        pm25_above_who=(pm25_avg > WHO_PM25_DAILY_LIMIT).astype("boolean").mask(pm25_avg.isna()),
        tourists=tourists,
        # NaN when either factor is missing (float64 keeps tourist counts exact up to 2**53).
        exposure_index=tourists.astype("float64") * pm25_avg,
    )
    return table[list(GOLD_SCHEMA)]
