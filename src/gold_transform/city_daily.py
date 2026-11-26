"""Build the gold table city_daily (one row = one city, one local day) from the silver tables.

Pure pandas code, no I/O. The inputs are the silver tables of one city, with `date` as the city's
local date (datetime.date; silver already derives it from time_nano in the city's time zone).
Silver also guarantees one row per measured hour (weather keeps the latest delivery), so gold does
not deduplicate again: a repeated measurement is a broken contract and stops the run.
Averages skip empty values; nothing is rounded.
"""

import pandas as pd

DATE = "date"
MEASUREMENT = "time_nano"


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
