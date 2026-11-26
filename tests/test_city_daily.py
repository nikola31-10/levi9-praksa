import math
from datetime import date

import pandas as pd
import pytest

import city_daily

D1 = date(2022, 4, 1)
D2 = date(2022, 4, 2)
NAN = float("nan")


def pollution_rows(rows: list[tuple[date, int, float, float]]) -> pd.DataFrame:
    """Silver pollution rows: (date, time_nano, pm2_5, pm10)."""
    return pd.DataFrame(rows, columns=["date", "time_nano", "pm2_5", "pm10"])


def weather_rows(rows: list[tuple[date, int, float, int, float]]) -> pd.DataFrame:
    """Silver weather rows: (date, time_nano, temperature, humidity, wind_speed_kmh)."""
    frame = pd.DataFrame(
        rows, columns=["date", "time_nano", "temperature", "humidity", "wind_speed_kmh"]
    )
    return frame.astype({"humidity": "Int64"})


# --- daily_pollution ---------------------------------------------------------------------------


def test_daily_pollution_aggregates_each_date_separately():
    pollution = pollution_rows(
        [
            (D1, 1, 10.0, 20.0),
            (D1, 2, 20.0, 40.0),
            (D2, 3, 30.0, 50.0),
        ]
    )

    result = city_daily.daily_pollution(pollution).set_index("date")

    assert result.loc[D1, "pm25_avg"] == 15.0
    assert result.loc[D1, "pm10_avg"] == 30.0
    assert result.loc[D1, "pm25_max"] == 20.0
    assert result.loc[D1, "hours_measured"] == 2
    assert result.loc[D2, "pm25_avg"] == 30.0
    assert result.loc[D2, "hours_measured"] == 1


def test_daily_pollution_returns_one_row_per_date_with_gold_columns():
    pollution = pollution_rows([(D2, 3, 1.0, 1.0), (D1, 1, 1.0, 1.0), (D1, 2, 1.0, 1.0)])

    result = city_daily.daily_pollution(pollution)

    assert list(result.columns) == ["date", "pm25_avg", "pm10_avg", "pm25_max", "hours_measured"]
    assert result["date"].tolist() == [D1, D2]


def test_daily_pollution_averages_skip_empty_values():
    pollution = pollution_rows(
        [
            (D1, 1, 10.0, NAN),
            (D1, 2, NAN, 40.0),
            (D1, 3, 20.0, NAN),
        ]
    )

    result = city_daily.daily_pollution(pollution).iloc[0]

    assert result["pm25_avg"] == 15.0
    assert result["pm25_max"] == 20.0
    assert result["pm10_avg"] == 40.0


def test_daily_pollution_counts_every_unique_hour_even_without_a_value():
    pollution = pollution_rows([(D1, 1, NAN, NAN), (D1, 2, NAN, NAN)])

    result = city_daily.daily_pollution(pollution).iloc[0]

    assert math.isnan(result["pm25_avg"])
    assert math.isnan(result["pm25_max"])
    assert result["hours_measured"] == 2


def test_daily_pollution_does_not_round():
    pollution = pollution_rows([(D1, 1, 1.0, 1.0), (D1, 2, 2.0, 2.0), (D1, 3, 2.0, 2.0)])

    result = city_daily.daily_pollution(pollution).iloc[0]

    assert result["pm25_avg"] == 5 / 3


def test_daily_pollution_rejects_a_measurement_counted_twice():
    # Silver guarantees one row per hour; a repeat would be averaged twice, so stop instead.
    pollution = pollution_rows([(D1, 1, 10.0, 20.0), (D1, 1, 30.0, 40.0)])

    with pytest.raises(ValueError, match="pollution"):
        city_daily.daily_pollution(pollution)


# --- daily_weather -----------------------------------------------------------------------------


def test_daily_weather_averages_each_date_separately():
    weather = weather_rows(
        [
            (D1, 1, 10.0, 70, 5.0),
            (D1, 2, 12.0, 81, 7.0),
            (D2, 3, -2.5, 90, 0.0),
        ]
    )

    result = city_daily.daily_weather(weather).set_index("date")

    assert list(result.reset_index().columns) == [
        "date",
        "temperature_avg",
        "humidity_avg",
        "wind_speed_avg",
    ]
    assert result.loc[D1, "temperature_avg"] == 11.0
    assert result.loc[D1, "humidity_avg"] == 75.5
    assert result.loc[D1, "wind_speed_avg"] == 6.0
    assert result.loc[D2, "temperature_avg"] == -2.5


def test_daily_weather_humidity_average_is_a_float():
    weather = weather_rows([(D1, 1, 10.0, 70, 5.0), (D1, 2, 10.0, 71, 5.0)])

    result = city_daily.daily_weather(weather)

    assert result["humidity_avg"].dtype == "float64"
    assert result["humidity_avg"].iloc[0] == 70.5


def test_daily_weather_averages_skip_empty_values():
    weather = weather_rows([(D1, 1, 10.0, 70, NAN), (D1, 2, NAN, None, 4.0)])

    result = city_daily.daily_weather(weather).iloc[0]

    assert result["temperature_avg"] == 10.0
    assert result["humidity_avg"] == 70.0
    assert result["wind_speed_avg"] == 4.0


def test_daily_weather_rejects_a_measurement_counted_twice():
    # Silver already keeps only the latest weather delivery per hour; gold must not see two.
    weather = weather_rows([(D1, 1, 10.0, 70, 5.0), (D1, 1, 11.0, 71, 6.0)])

    with pytest.raises(ValueError, match="weather"):
        city_daily.daily_weather(weather)
