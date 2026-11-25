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
