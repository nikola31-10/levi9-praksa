import math

import pandas as pd
import pytest

import transforms

# --- ms_to_kmh ---------------------------------------------------------------------------------


def test_ms_to_kmh_multiplies_by_3_6():
    speeds = pd.Series([1.0, 10.71, 0.0])

    result = transforms.ms_to_kmh(speeds)

    assert result.tolist() == pytest.approx([3.6, 38.556, 0.0])


def test_ms_to_kmh_keeps_missing_values_missing():
    result = transforms.ms_to_kmh(pd.Series([float("nan")]))

    assert math.isnan(result.iloc[0])


def test_ms_to_kmh_does_not_change_input():
    speeds = pd.Series([2.0])

    transforms.ms_to_kmh(speeds)

    assert speeds.tolist() == [2.0]


# --- parse_delivery_time -----------------------------------------------------------------------

WEATHER_KEY = (
    "bronze/weather/1979 - Zelena 27, Lviv, Ukraine/01-04-2022/"
    "levi9-hack9-weather-firehose-2-2022-04-01-00-50-43-ac97d712-ab43-386c-b8cb-ac393cb147d4"
)


def test_parse_delivery_time_reads_utc_timestamp_from_file_name():
    result = transforms.parse_delivery_time(WEATHER_KEY)

    assert result == pd.Timestamp("2022-04-01 00:50:43", tz="UTC")


def test_parse_delivery_time_ignores_digits_in_folders_and_uuid():
    key = "bronze/weather/x/16-05-2022/levi9-hack9-weather-firehose-2-2022-05-16-10-20-43-2022-1"

    result = transforms.parse_delivery_time(key)

    assert result == pd.Timestamp("2022-05-16 10:20:43", tz="UTC")


def test_parse_delivery_time_rejects_name_without_timestamp():
    with pytest.raises(ValueError, match="delivery time"):
        transforms.parse_delivery_time("bronze/weather/x/01-04-2022/unexpected-file.csv")


# --- cast_pollution / cast_weather -------------------------------------------------------------
# Raw rows as the handler reads them: every value is text (real values from bronze).

COMMON_RAW = {
    "name": "1979 - Zelena 27, Lviv, Ukraine",
    "time_nano": "1648771620000000000",
    "time_date": "2022-04-01 02:07:00",
    "location_latitude": "49.833325",
    "location_longitude": "24.039184",
    "location_name": "Zelena 27, Lviv, Ukraine",
}
POLLUTION_RAW = {
    **COMMON_RAW,
    "measurement_pm10Atmo": "None",
    "measurement_pm25Atmo": "28.43",
    "measurement_pm100Atmo": "40.4",
}
WEATHER_RAW = {
    **COMMON_RAW,
    "weather_temperature": "5.68",
    "weather_feelsLike": "2.12",
    "weather_pressure": "995",
    "weather_humidity": "97",
    "weather_dewPoint": "5.24",
    "weather_clouds": "100",
    "weather_windSpeed": "5.14",
    "weather_windDeg": "69",
    "weather_windGust": "11.24",
}


def _raw(row: dict) -> pd.DataFrame:
    return pd.DataFrame([row], dtype=str)


def test_cast_pollution_renames_columns_and_drops_time_date():
    result = transforms.cast_pollution(_raw(POLLUTION_RAW))

    assert list(result.columns) == [
        "location",
        "location_name",
        "latitude",
        "longitude",
        "time_nano",
        "pm1_0",
        "pm2_5",
        "pm10",
    ]


def test_cast_pollution_sets_numeric_types():
    result = transforms.cast_pollution(_raw(POLLUTION_RAW))

    assert result["time_nano"].dtype == "int64"
    assert result["time_nano"].iloc[0] == 1648771620000000000
    for column in ("latitude", "longitude", "pm1_0", "pm2_5", "pm10"):
        assert result[column].dtype == "float64", column
    assert pd.api.types.is_string_dtype(result["location"])
    assert result["latitude"].iloc[0] == 49.833325
    assert result["pm2_5"].iloc[0] == 28.43
    assert result["pm10"].iloc[0] == 40.4


def test_cast_pollution_turns_none_text_into_missing_value():
    result = transforms.cast_pollution(_raw(POLLUTION_RAW))

    assert math.isnan(result["pm1_0"].iloc[0])


def test_cast_weather_renames_columns_with_units():
    result = transforms.cast_weather(_raw(WEATHER_RAW))

    assert list(result.columns) == [
        "location",
        "location_name",
        "latitude",
        "longitude",
        "time_nano",
        "temperature",
        "feels_like",
        "pressure",
        "humidity",
        "dew_point",
        "clouds",
        "wind_speed_kmh",
        "wind_deg",
        "wind_gust_kmh",
    ]


def test_cast_weather_converts_wind_speed_and_gust_to_kmh():
    result = transforms.cast_weather(_raw(WEATHER_RAW))

    assert result["wind_speed_kmh"].iloc[0] == pytest.approx(18.504)
    assert result["wind_gust_kmh"].iloc[0] == pytest.approx(40.464)


def test_cast_weather_sets_integer_and_float_types():
    result = transforms.cast_weather(_raw(WEATHER_RAW))

    for column in ("time_nano", "pressure", "humidity", "clouds", "wind_deg"):
        assert result[column].dtype == "int64", column
    for column in ("temperature", "feels_like", "dew_point", "wind_speed_kmh", "wind_gust_kmh"):
        assert result[column].dtype == "float64", column
    assert result["pressure"].iloc[0] == 995
    assert result["temperature"].iloc[0] == 5.68


def test_cast_keeps_delivery_time_for_deduplication():
    raw = _raw(WEATHER_RAW)
    raw["delivered_at"] = pd.Timestamp("2022-04-01 00:50:43", tz="UTC")

    result = transforms.cast_weather(raw)

    assert result["delivered_at"].iloc[0] == pd.Timestamp("2022-04-01 00:50:43", tz="UTC")


def test_cast_rejects_missing_column():
    raw = _raw(WEATHER_RAW).drop(columns=["weather_windGust"])

    with pytest.raises(ValueError, match="weather_windGust"):
        transforms.cast_weather(raw)


def test_cast_rejects_unexpected_column():
    raw = _raw({**POLLUTION_RAW, "measurement_pm40Atmo": "1.0"})

    with pytest.raises(ValueError, match="measurement_pm40Atmo"):
        transforms.cast_pollution(raw)


def test_cast_rejects_non_numeric_value():
    raw = _raw({**WEATHER_RAW, "weather_temperature": "warm"})

    with pytest.raises(ValueError, match="weather_temperature"):
        transforms.cast_weather(raw)


def test_cast_does_not_change_input():
    raw = _raw(WEATHER_RAW)
    before = raw.copy()

    transforms.cast_weather(raw)

    pd.testing.assert_frame_equal(raw, before)


# --- add_time_columns --------------------------------------------------------------------------


def _times(*nanos: int) -> pd.DataFrame:
    return pd.DataFrame({"time_nano": pd.Series(nanos, dtype="int64")})


def test_add_time_columns_adds_utc_timestamp():
    result = transforms.add_time_columns(_times(1648771620000000000))

    assert result["measured_at"].iloc[0] == pd.Timestamp("2022-04-01 00:07:00", tz="UTC")
    assert str(result["measured_at"].dt.tz) == "UTC"


def test_add_time_columns_adds_iso_8601_text_in_utc():
    result = transforms.add_time_columns(_times(1648771620000000000))

    assert result["measured_at_iso"].iloc[0] == "2022-04-01T00:07:00Z"


def test_add_time_columns_uses_lviv_local_date():
    result = transforms.add_time_columns(_times(1648771620000000000))

    assert result["date"].iloc[0] == "2022-04-01"


def test_add_time_columns_moves_late_utc_evening_to_next_lviv_day():
    # 2022-04-01 21:07 UTC is 2022-04-02 00:07 in Lviv (EEST, UTC+3).
    late_evening = pd.Timestamp("2022-04-01 21:07", tz="UTC").value

    result = transforms.add_time_columns(_times(late_evening))

    assert result["measured_at_iso"].iloc[0] == "2022-04-01T21:07:00Z"
    assert result["date"].iloc[0] == "2022-04-02"


def test_add_time_columns_follows_lviv_winter_time():
    # 2022-01-15 21:30 UTC is 23:30 in Lviv (EET, UTC+2): still the same day.
    winter_evening = pd.Timestamp("2022-01-15 21:30", tz="UTC").value

    result = transforms.add_time_columns(_times(winter_evening))

    assert result["date"].iloc[0] == "2022-01-15"


def test_add_time_columns_does_not_change_input():
    times = _times(1648771620000000000)

    transforms.add_time_columns(times)

    assert list(times.columns) == ["time_nano"]


# --- keep_latest_delivery ----------------------------------------------------------------------

LVIV = "1979 - Zelena 27, Lviv, Ukraine"
HOUR_1 = pd.Timestamp("2022-04-01 00:07", tz="UTC").value
HOUR_2 = pd.Timestamp("2022-04-01 01:07", tz="UTC").value


def _delivery(location: str, time_nano: int, delivered: str, temperature: float) -> dict:
    return {
        "location": location,
        "time_nano": time_nano,
        "temperature": temperature,
        "delivered_at": pd.Timestamp(delivered, tz="UTC"),
    }


def test_keep_latest_delivery_keeps_later_of_differing_pair():
    # The later delivery is listed first: the result must not depend on input order.
    rows = pd.DataFrame(
        [
            _delivery(LVIV, HOUR_1, "2022-04-01 00:50:43", 6.02),
            _delivery(LVIV, HOUR_1, "2022-04-01 00:20:43", 5.68),
        ]
    )

    result = transforms.keep_latest_delivery(rows)

    assert result["temperature"].tolist() == [6.02]


def test_keep_latest_delivery_collapses_identical_pair():
    rows = pd.DataFrame(
        [
            _delivery(LVIV, HOUR_1, "2022-04-01 00:20:43", 28.43),
            _delivery(LVIV, HOUR_1, "2022-04-01 00:50:43", 28.43),
        ]
    )

    result = transforms.keep_latest_delivery(rows)

    assert len(result) == 1


def test_keep_latest_delivery_keeps_distinct_hours_and_locations_sorted():
    rows = pd.DataFrame(
        [
            _delivery(LVIV, HOUR_2, "2022-04-01 01:20:43", 2.0),
            _delivery("other location", HOUR_1, "2022-04-01 00:20:43", 3.0),
            _delivery(LVIV, HOUR_1, "2022-04-01 00:20:43", 1.0),
        ]
    )

    result = transforms.keep_latest_delivery(rows)

    assert result["time_nano"].tolist() == [HOUR_1, HOUR_1, HOUR_2]
    assert sorted(result["temperature"].tolist()) == [1.0, 2.0, 3.0]
    assert result.index.tolist() == [0, 1, 2]


def test_keep_latest_delivery_drops_technical_delivery_column():
    rows = pd.DataFrame([_delivery(LVIV, HOUR_1, "2022-04-01 00:20:43", 1.0)])

    result = transforms.keep_latest_delivery(rows)

    assert "delivered_at" not in result.columns


def test_keep_latest_delivery_does_not_change_input():
    rows = pd.DataFrame(
        [
            _delivery(LVIV, HOUR_1, "2022-04-01 00:50:43", 6.02),
            _delivery(LVIV, HOUR_1, "2022-04-01 00:20:43", 5.68),
        ]
    )
    before = rows.copy()

    transforms.keep_latest_delivery(rows)

    pd.testing.assert_frame_equal(rows, before)


# --- to_silver ---------------------------------------------------------------------------------


def _raw_files(*rows: tuple[dict, str]) -> pd.DataFrame:
    """Raw rows (all text) with the delivery time the handler takes from each file name."""
    raw = pd.DataFrame([row for row, _ in rows], dtype=str)
    raw["delivered_at"] = [pd.Timestamp(delivered, tz="UTC") for _, delivered in rows]
    return raw


def test_to_silver_weather_dedups_types_and_orders_columns():
    hour_2 = {**WEATHER_RAW, "time_nano": "1648775220000000000", "time_date": "2022-04-01 03:07:00"}
    raw = _raw_files(
        ({**WEATHER_RAW, "weather_temperature": "6.02"}, "2022-04-01 00:50:43"),
        (WEATHER_RAW, "2022-04-01 00:20:43"),
        (hour_2, "2022-04-01 01:20:43"),
    )

    result, _ = transforms.to_silver(raw, "weather")

    assert list(result.columns) == [
        "location",
        "location_name",
        "latitude",
        "longitude",
        "time_nano",
        "measured_at",
        "measured_at_iso",
        "temperature",
        "feels_like",
        "pressure",
        "humidity",
        "dew_point",
        "clouds",
        "wind_speed_kmh",
        "wind_deg",
        "wind_gust_kmh",
        "date",
    ]
    assert result["measured_at_iso"].tolist() == ["2022-04-01T00:07:00Z", "2022-04-01T01:07:00Z"]
    assert result["temperature"].tolist() == [6.02, 5.68]
    assert result["wind_speed_kmh"].iloc[0] == pytest.approx(18.504)
    assert result["date"].tolist() == ["2022-04-01", "2022-04-01"]


def test_to_silver_pollution_keeps_one_row_per_hour():
    raw = _raw_files(
        (POLLUTION_RAW, "2022-04-01 00:20:43"),
        (POLLUTION_RAW, "2022-04-01 00:50:43"),
    )

    result, _ = transforms.to_silver(raw, "pollution")

    assert len(result) == 1
    assert list(result.columns)[-1] == "date"
    assert {"pm1_0", "pm2_5", "pm10", "measured_at"} <= set(result.columns)


def test_to_silver_rejects_unknown_dataset():
    with pytest.raises(ValueError, match="sensor"):
        transforms.to_silver(_raw_files((POLLUTION_RAW, "2022-04-01 00:20:43")), "sensor")


# --- regressions from the code review ----------------------------------------------------------


def test_cast_rejects_column_missing_in_only_some_files():
    # pd.concat takes the union of headers, so a column missing from one file used to become a
    # silent null in silver instead of a schema error.
    complete = _raw(POLLUTION_RAW)
    without_location_name = _raw(POLLUTION_RAW).drop(columns=["location_name"])
    raw = pd.concat([complete, without_location_name], ignore_index=True)

    with pytest.raises(ValueError, match="location_name"):
        transforms.cast_pollution(raw)


@pytest.mark.parametrize("bad", ["", " ", "nan", "NaN"])
def test_cast_rejects_empty_or_nan_text_in_numeric_column(bad):
    # Only the literal "None" marker may become null; anything else that parses to NaN is an error.
    raw = _raw({**POLLUTION_RAW, "measurement_pm25Atmo": bad})

    with pytest.raises(ValueError, match="measurement_pm25Atmo"):
        transforms.cast_pollution(raw)


def test_cast_rejects_empty_text_column():
    raw = _raw({**POLLUTION_RAW, "location_name": ""})

    with pytest.raises(ValueError, match="location_name"):
        transforms.cast_pollution(raw)


# --- data quality: deliberately bad rows (DP-7) ------------------------------------------------
# Every test mixes one good row with one bad row: the good row must reach silver, the bad one must
# be dropped and counted under its reason, and rows_in == rows_out + rows_dropped.

GOOD_DELIVERY = "2022-04-01 00:20:43"
HOUR_2_NANO = "1648775220000000000"  # 2022-04-01 01:07 UTC, one hour after the rows above


def _good_and_bad(good: dict, bad: dict) -> pd.DataFrame:
    """A good row and a bad row for two different hours (so neither is a duplicate)."""
    return _raw_files((good, GOOD_DELIVERY), ({**bad, "time_nano": HOUR_2_NANO}, GOOD_DELIVERY))


def _assert_only_good_row_kept(table: pd.DataFrame, report, reason: str) -> None:
    assert table["time_nano"].tolist() == [1648771620000000000]
    assert report.as_dict() == {
        "rows_in": 2,
        "rows_out": 1,
        "rows_dropped": 1,
        "dropped": {reason: 1},
    }


@pytest.mark.parametrize(
    ("column", "value", "reason"),
    [
        ("measurement_pm25Atmo", "-1.0", "out_of_range"),  # a negative concentration
        ("measurement_pm100Atmo", "5000", "out_of_range"),  # far above any real PM10 reading
        ("measurement_pm100Atmo", "abc", "non_numeric"),
        ("measurement_pm25Atmo", "None", "empty"),  # only pm1_0 may be "None"
        ("measurement_pm25Atmo", "", "empty"),
        ("location_name", "", "empty"),
        ("location_latitude", "123.0", "out_of_range"),
    ],
)
def test_to_silver_pollution_drops_bad_row(column, value, reason):
    raw = _good_and_bad(POLLUTION_RAW, {**POLLUTION_RAW, column: value})

    table, report = transforms.to_silver(raw, "pollution")

    _assert_only_good_row_kept(table, report, reason)


def test_to_silver_pollution_keeps_null_pm1_0():
    # pm1_0 is "None" in every real row: emptiness there is expected, not a bad row.
    raw = _raw_files((POLLUTION_RAW, GOOD_DELIVERY))

    table, report = transforms.to_silver(raw, "pollution")

    assert len(table) == 1
    assert math.isnan(table["pm1_0"].iloc[0])
    assert report.rows_dropped == 0


@pytest.mark.parametrize(
    ("column", "value", "reason"),
    [
        ("weather_humidity", "140", "out_of_range"),  # humidity is a percentage
        ("weather_clouds", "-5", "out_of_range"),
        ("weather_windDeg", "361", "out_of_range"),
        ("weather_windSpeed", "-0.5", "out_of_range"),
        ("weather_pressure", "200", "out_of_range"),
        ("weather_temperature", "75", "out_of_range"),  # hotter than any place on Earth
        ("weather_temperature", "warm", "non_numeric"),
        ("weather_pressure", "995.5", "non_numeric"),  # an integer column
        ("weather_temperature", "nan", "non_numeric"),
        ("weather_temperature", "None", "empty"),  # "None" may not become a null temperature
        ("weather_windGust", " ", "empty"),
    ],
)
def test_to_silver_weather_drops_bad_row(column, value, reason):
    raw = _good_and_bad(WEATHER_RAW, {**WEATHER_RAW, column: value})

    table, report = transforms.to_silver(raw, "weather")

    _assert_only_good_row_kept(table, report, reason)


def test_to_silver_weather_drops_row_from_file_without_a_column():
    # pd.concat fills a column missing from one file with NaN: that row has an empty value.
    good = _raw_files((WEATHER_RAW, GOOD_DELIVERY))
    bad = _raw_files(({**WEATHER_RAW, "time_nano": HOUR_2_NANO}, GOOD_DELIVERY)).drop(
        columns=["weather_windGust"]
    )
    raw = pd.concat([good, bad], ignore_index=True)

    table, report = transforms.to_silver(raw, "weather")

    _assert_only_good_row_kept(table, report, "empty")


def test_to_silver_counts_removed_duplicates():
    raw = _raw_files(
        ({**WEATHER_RAW, "weather_temperature": "6.02"}, "2022-04-01 00:50:43"),
        (WEATHER_RAW, "2022-04-01 00:20:43"),
    )

    table, report = transforms.to_silver(raw, "weather")

    assert table["temperature"].tolist() == [6.02]
    assert report.as_dict()["dropped"] == {"duplicate": 1}


def test_to_silver_counts_each_dropped_row_once_across_reasons():
    raw = _raw_files(
        (WEATHER_RAW, "2022-04-01 00:20:43"),
        (WEATHER_RAW, "2022-04-01 00:50:43"),  # duplicate of the first
        ({**WEATHER_RAW, "time_nano": HOUR_2_NANO, "weather_humidity": ""}, GOOD_DELIVERY),
        (
            {**WEATHER_RAW, "time_nano": "1648778820000000000", "weather_clouds": "101"},
            GOOD_DELIVERY,
        ),
    )

    table, report = transforms.to_silver(raw, "weather")

    assert len(table) == 1
    assert report.as_dict() == {
        "rows_in": 4,
        "rows_out": 1,
        "rows_dropped": 3,
        "dropped": {"empty": 1, "out_of_range": 1, "duplicate": 1},
    }


def test_to_silver_with_only_bad_rows_returns_empty_table():
    # The handler refuses to write an empty table; the pure function just reports it.
    raw = _raw_files(({**POLLUTION_RAW, "measurement_pm25Atmo": "-1"}, GOOD_DELIVERY))

    table, report = transforms.to_silver(raw, "pollution")

    assert table.empty
    assert list(table.columns)[-1] == "date"
    assert report.as_dict()["dropped"] == {"out_of_range": 1}


def test_cast_rejects_none_text_in_non_nullable_column():
    # Bad rows are removed before casting; if one slips through, casting must still fail loudly.
    raw = _raw({**WEATHER_RAW, "weather_temperature": "None"})

    with pytest.raises(ValueError, match="weather_temperature"):
        transforms.cast_weather(raw)


# --- hardening (security pass) -----------------------------------------------------------------


@pytest.mark.parametrize("column", ["time_nano", "weather_pressure"])
def test_to_silver_drops_integer_too_large_for_int64(column):
    # Casting it would raise OverflowError and fail the whole run instead of dropping one row.
    # Built by hand: _good_and_bad would overwrite a bad time_nano with a valid one.
    bad = {**WEATHER_RAW, "time_nano": HOUR_2_NANO, column: "9" * 30}
    raw = _raw_files((WEATHER_RAW, GOOD_DELIVERY), (bad, GOOD_DELIVERY))

    table, report = transforms.to_silver(raw, "weather")

    _assert_only_good_row_kept(table, report, "non_numeric")


# --- review findings (code review + security audit) --------------------------------------------


@pytest.mark.parametrize(
    "time_nano",
    [
        "0",  # 1970-01-01: would create a partition no other source joins
        "-1",
        "9223372036854775000",  # year 2262: overflows when converted to Lviv time
        str(pd.Timestamp("2200-01-01", tz="UTC").value),
    ],
)
def test_to_silver_drops_implausible_time_nano(time_nano):
    bad = {**WEATHER_RAW, "time_nano": time_nano}
    raw = _raw_files((WEATHER_RAW, GOOD_DELIVERY), (bad, GOOD_DELIVERY))

    table, report = transforms.to_silver(raw, "weather")

    _assert_only_good_row_kept(table, report, "out_of_range")
