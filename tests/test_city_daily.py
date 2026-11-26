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


# --- GOLD_SCHEMA (contract for DP-13) ----------------------------------------------------------


def test_gold_schema_is_the_contract_names_order_and_types():
    assert list(city_daily.GOLD_SCHEMA.items()) == [
        ("city", "string"),
        ("country", "string"),
        ("station_id", "bigint"),
        ("date", "date"),
        ("pm25_avg", "double"),
        ("pm10_avg", "double"),
        ("pm25_max", "double"),
        ("pm25_above_who", "boolean"),
        ("temperature_avg", "double"),
        ("humidity_avg", "double"),
        ("wind_speed_avg", "double"),
        ("hours_measured", "bigint"),
        ("is_complete_day", "boolean"),
        ("tourists", "bigint"),
        ("exposure_index", "double"),
    ]


# --- daily_tourists ----------------------------------------------------------------------------

IASI_NFC = "Ia\u0219i"  # ș as one code point
IASI_NFD = "Ias\u0326i"  # s + combining comma below


def tourist_rows(rows: list[tuple[str, int, date]]) -> pd.DataFrame:
    """Silver tourist rows: (city, estimated_no_people, date)."""
    frame = pd.DataFrame(rows, columns=["city", "estimated_no_people", "date"])
    return frame.astype({"estimated_no_people": "Int64"})


def test_daily_tourists_keeps_only_the_city():
    tourist = tourist_rows([("Lviv", 100, D1), ("Kyiv", 999, D1), ("Lviv", 200, D2)])

    result = city_daily.daily_tourists(tourist, "Lviv")

    assert list(result.columns) == ["date", "tourists"]
    assert result.sort_values("date")["tourists"].tolist() == [100, 200]


def test_daily_tourists_matches_the_city_name_in_nfc_form():
    tourist = tourist_rows([(IASI_NFD, 300, D1)])

    result = city_daily.daily_tourists(tourist, IASI_NFC)

    assert result["tourists"].tolist() == [300]


def test_daily_tourists_ignores_a_row_without_a_city_name():
    tourist = pd.concat(
        [tourist_rows([("Lviv", 100, D1)]), tourist_rows([(None, 999, D2)])], ignore_index=True
    )

    result = city_daily.daily_tourists(tourist, "Lviv")

    assert result["tourists"].tolist() == [100]


def test_daily_tourists_rejects_two_counts_for_one_day():
    tourist = tourist_rows([("Lviv", 100, D1), ("Lviv", 100, D1)])

    with pytest.raises(ValueError, match="tourist"):
        city_daily.daily_tourists(tourist, "Lviv")


# --- build_city_daily --------------------------------------------------------------------------

D3 = date(2022, 4, 3)


def build(pollution=None, weather=None, tourist=None, **overrides) -> pd.DataFrame:
    """build_city_daily for Lviv, 2022-04-01 – 2022-04-03, with empty inputs by default."""
    arguments = {
        "city": "Lviv",
        "country": "Ukraine",
        "station_id": 1979,
        "date_from": D1,
        "date_to": D3,
        **overrides,
    }
    return city_daily.build_city_daily(
        pollution if pollution is not None else pollution_rows([]),
        weather if weather is not None else weather_rows([]),
        tourist if tourist is not None else tourist_rows([]),
        **arguments,
    )


def hourly_pollution(day: date, hours: int, pm2_5: float = 28.43, pm10: float = 40.4):
    start = {D1: 0, D2: 100, D3: 200}.get(day, 300)
    return pollution_rows([(day, start + hour, pm2_5, pm10) for hour in range(hours)])


def test_build_returns_one_row_per_date_in_contract_column_order():
    result = build(hourly_pollution(D1, 22))

    assert list(result.columns) == list(city_daily.GOLD_SCHEMA)
    assert result["date"].tolist() == [D1, D2, D3]


def test_build_drops_dates_outside_the_range():
    outside = pollution_rows([(date(2022, 3, 31), 1, 1.0, 1.0), (date(2022, 4, 4), 2, 1.0, 1.0)])

    result = build(pd.concat([outside, hourly_pollution(D2, 22)], ignore_index=True))

    assert result["date"].tolist() == [D1, D2, D3]
    assert result["hours_measured"].tolist() == [0, 22, 0]


def test_build_fills_city_country_and_station_on_every_row():
    result = build()

    assert result["city"].tolist() == ["Lviv"] * 3
    assert result["country"].tolist() == ["Ukraine"] * 3
    assert result["station_id"].tolist() == [1979] * 3


def test_build_writes_the_city_name_in_nfc_form():
    result = build(city=IASI_NFD, country="Romania")

    assert result["city"].tolist() == [IASI_NFC] * 3


def test_build_joins_pollution_weather_and_tourist_on_date():
    weather = weather_rows([(D1, 1, 10.0, 70, 5.0), (D2, 2, 12.0, 80, 7.0)])
    tourist = tourist_rows([("Lviv", 19709, D1), ("Kyiv", 1, D1)])

    result = build(hourly_pollution(D1, 22), weather, tourist).set_index("date")

    assert result.loc[D1, "pm25_avg"] == pytest.approx(28.43)
    assert result.loc[D1, "temperature_avg"] == 10.0
    assert result.loc[D1, "tourists"] == 19709
    # A day with weather but no pollution still has its weather values.
    assert math.isnan(result.loc[D2, "pm25_avg"])
    assert result.loc[D2, "temperature_avg"] == 12.0


def test_build_keeps_a_day_without_tourist_data_with_null_tourists_and_exposure():
    result = build(hourly_pollution(D1, 22)).set_index("date")

    assert result.loc[D1, "tourists"] is pd.NA
    assert math.isnan(result.loc[D1, "exposure_index"])


def test_build_exposure_index_is_tourists_times_pm25_avg_without_rounding():
    tourist = tourist_rows([("Lviv", 19709, D1), ("Lviv", 5, D2)])

    result = build(hourly_pollution(D1, 1, pm2_5=28.43), tourist=tourist).set_index("date")

    assert result.loc[D1, "exposure_index"] == 19709 * 28.43
    # Tourists but no pollution: exposure is unknown, not zero.
    assert math.isnan(result.loc[D2, "exposure_index"])


def test_build_pm25_above_who_is_strictly_above_15():
    pollution = pd.concat(
        [
            hourly_pollution(D1, 1, pm2_5=15.0),
            hourly_pollution(D2, 1, pm2_5=15.01),
        ],
        ignore_index=True,
    )

    result = build(pollution)

    assert result["pm25_above_who"].tolist() == [False, True, pd.NA]


def test_build_is_complete_day_from_20_measured_hours():
    pollution = pd.concat([hourly_pollution(D1, 19), hourly_pollution(D2, 20)], ignore_index=True)

    result = build(pollution)

    assert result["hours_measured"].tolist() == [19, 20, 0]
    assert result["is_complete_day"].tolist() == [False, True, False]


def test_build_day_without_any_data_has_nulls_and_zero_hours():
    result = build().iloc[0]

    assert result["hours_measured"] == 0
    # bool() of pd.NA raises, so this also checks that the flag is never null.
    assert not result["is_complete_day"]
    for column in ["pm25_avg", "pm10_avg", "pm25_max", "temperature_avg", "humidity_avg"]:
        assert math.isnan(result[column])
    assert result["pm25_above_who"] is pd.NA
    assert result["tourists"] is pd.NA


def test_build_rejects_an_empty_date_range():
    with pytest.raises(ValueError, match="date"):
        build(date_from=D3, date_to=D1)
