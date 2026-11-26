import json
import logging
from datetime import date

import awswrangler as wr
import boto3
import pandas as pd
import pytest
from moto import mock_aws

import city_daily
from gold_transform import handler as gold

REGION = "eu-north-1"
BUCKET = "data-lake-bucket"
SILVER_DATABASE = "silver_db"
GOLD_DATABASE = "gold_db"
LOCATION = "1979 - Zelena 27, Lviv, Ukraine"
D1, D2, D3 = date(2022, 4, 1), date(2022, 4, 2), date(2022, 4, 3)
GOLD_PATH = "gold/city_daily/"

CONFIG = {
    "bucket": BUCKET,
    "silver_prefix": "silver",
    "gold_prefix": "gold",
    "database": GOLD_DATABASE,
    "table": "city_daily",
    "location": LOCATION,
    "city": "Lviv",
    "country": "Ukraine",
    "station_id": 1979,
    "date_from": D1,
    "date_to": D3,
}


@pytest.fixture
def aws(monkeypatch):
    # Fake credentials so nothing can ever reach a real AWS account.
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        s3 = boto3.client("s3", region_name=REGION)
        s3.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": REGION})
        glue = boto3.client("glue", region_name=REGION)
        for database in (SILVER_DATABASE, GOLD_DATABASE):
            glue.create_database(DatabaseInput={"Name": database})
        yield s3


def _write_silver(dataset: str, frame: pd.DataFrame) -> None:
    """Write a silver table exactly as the silver Lambda does (Parquet partitioned by date)."""
    wr.s3.to_parquet(
        df=frame,
        path=f"s3://{BUCKET}/silver/{dataset}/",
        dataset=True,
        mode="overwrite",
        partition_cols=["date"],
        database=SILVER_DATABASE,
        table=dataset,
        dtype={"date": "date"},
    )


def _pollution(rows, location=LOCATION) -> pd.DataFrame:
    """rows: (date, time_nano, pm2_5)."""
    return pd.DataFrame(
        {
            "location": location,
            "time_nano": [nano for _, nano, _ in rows],
            "pm1_0": float("nan"),
            "pm2_5": [pm for _, _, pm in rows],
            "pm10": 40.4,
            "date": [day.isoformat() for day, _, _ in rows],
        }
    )


def _weather(rows, location=LOCATION) -> pd.DataFrame:
    """rows: (date, time_nano, temperature)."""
    return pd.DataFrame(
        {
            "location": location,
            "time_nano": [nano for _, nano, _ in rows],
            "temperature": [temp for _, _, temp in rows],
            "humidity": pd.array([70] * len(rows), dtype="Int64"),
            "wind_speed_kmh": 7.2,
            "date": [day.isoformat() for day, _, _ in rows],
        }
    )


def _tourist(rows) -> pd.DataFrame:
    """rows: (city, count, date)."""
    return pd.DataFrame(
        {
            "city": [city for city, _, _ in rows],
            "estimated_no_people": pd.array([n for _, n, _ in rows], dtype="Int64"),
            "date": [day.isoformat() for _, _, day in rows],
        }
    )


def _seed_silver() -> None:
    """D1: 2 hours, D2: 1 hour, D3: no data; one pollution hour outside the range."""
    _write_silver(
        "pollution",
        _pollution([(D1, 1, 10.0), (D1, 2, 20.0), (D2, 3, 30.0), (date(2022, 3, 31), 0, 99.0)]),
    )
    _write_silver("weather", _weather([(D1, 1, 4.0), (D1, 2, 6.0), (D2, 3, -1.0)]))
    _write_silver("tourist", _tourist([("Lviv", 19709, D1), ("Kyiv", 30714, D1)]))


def _gold_keys(s3) -> list[str]:
    response = s3.list_objects_v2(Bucket=BUCKET, Prefix=GOLD_PATH)
    return [obj["Key"] for obj in response.get("Contents", [])]


def _read_gold() -> pd.DataFrame:
    return wr.s3.read_parquet(f"s3://{BUCKET}/{GOLD_PATH}", dataset=True).sort_values("date")


# --- happy path --------------------------------------------------------------------------------


def test_writes_one_row_per_date_with_the_gold_metrics(aws):
    _seed_silver()

    gold.build_gold(**CONFIG)

    table = _read_gold().reset_index(drop=True)
    assert len(table) == 3
    assert [str(d) for d in table["date"]] == ["2022-04-01", "2022-04-02", "2022-04-03"]
    first = table.iloc[0]
    assert first["pm25_avg"] == 15.0
    assert first["temperature_avg"] == 5.0
    assert first["hours_measured"] == 2
    assert first["tourists"] == 19709
    assert first["exposure_index"] == 19709 * 15.0
    assert table.iloc[2]["hours_measured"] == 0


def test_gold_files_are_not_partitioned(aws):
    _seed_silver()

    gold.build_gold(**CONFIG)

    keys = _gold_keys(aws)
    assert keys
    assert all("/" not in key[len(GOLD_PATH) :] for key in keys)
    assert all(key.endswith(".parquet") for key in keys)


def test_registers_glue_table_with_the_contract_columns_in_order(aws):
    _seed_silver()

    gold.build_gold(**CONFIG)

    table = boto3.client("glue", region_name=REGION).get_table(
        DatabaseName=GOLD_DATABASE, Name="city_daily"
    )["Table"]
    columns = [(c["Name"], c["Type"]) for c in table["StorageDescriptor"]["Columns"]]
    assert columns == list(city_daily.GOLD_SCHEMA.items())
    assert table.get("PartitionKeys", []) == []
    assert table["StorageDescriptor"]["Location"] == f"s3://{BUCKET}/{GOLD_PATH}"


def test_rerun_replaces_gold_instead_of_appending(aws):
    _seed_silver()
    aws.put_object(Bucket=BUCKET, Key=f"{GOLD_PATH}stale.parquet", Body=b"old")

    gold.build_gold(**CONFIG)
    gold.build_gold(**CONFIG)

    assert f"{GOLD_PATH}stale.parquet" not in _gold_keys(aws)
    assert len(_read_gold()) == 3


def test_returns_summary_counts(aws):
    _seed_silver()

    summary = gold.build_gold(**CONFIG)

    assert summary == {
        "table": "city_daily",
        "rows": 3,
        "dates": 3,
        "complete_days": 0,
        "days_without_pollution": 1,
        "days_without_weather": 1,
        "days_without_tourists": 2,
    }


# --- log line ----------------------------------------------------------------------------------


def _summary_lines(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if '"gold_summary"' in r.getMessage()]


def test_logs_one_structured_summary_line(aws, caplog):
    _seed_silver()
    caplog.set_level(logging.INFO)

    summary = gold.build_gold(**CONFIG)

    lines = _summary_lines(caplog)
    assert len(lines) == 1
    assert json.loads(lines[0].getMessage()) == {"event": "gold_summary", **summary}


def test_summary_is_a_warning_when_a_day_has_no_data(aws, caplog):
    _seed_silver()  # D3 has no pollution, weather or tourists
    caplog.set_level(logging.INFO)

    gold.build_gold(**CONFIG)

    assert _summary_lines(caplog)[0].levelname == "WARNING"


def test_summary_is_info_when_every_day_has_all_sources(aws, caplog):
    _seed_silver()
    caplog.set_level(logging.INFO)

    gold.build_gold(**{**CONFIG, "date_to": D1})

    assert _summary_lines(caplog)[0].levelname == "INFO"


def test_log_contains_no_row_values(aws, caplog):
    _seed_silver()
    caplog.set_level(logging.DEBUG)

    gold.build_gold(**CONFIG)

    # Only our module's records: botocore/moto DEBUG output holds S3 XML with timestamps such as
    # "...:15.000Z", which made a whole-log check flaky.
    ours = "\n".join(r.getMessage() for r in caplog.records if r.pathname == gold.__file__)
    assert "gold_summary" in ours
    assert "19709" not in ours
    assert "15.0" not in ours


def test_writes_with_the_gold_schema_as_dtype(aws, monkeypatch):
    # The Glue types must come from the contract, not from whatever pandas dtypes reach the writer.
    _seed_silver()
    calls = []
    real_to_parquet = wr.s3.to_parquet

    def spy(**kwargs):
        calls.append(kwargs)
        return real_to_parquet(**kwargs)

    monkeypatch.setattr(gold.wr.s3, "to_parquet", spy)

    gold.build_gold(**CONFIG)

    assert len(calls) == 1
    assert calls[0]["dtype"] == city_daily.GOLD_SCHEMA
    assert "partition_cols" not in calls[0]
    assert calls[0]["mode"] == "overwrite"


# --- guards: nothing is written ----------------------------------------------------------------


def test_missing_silver_table_fails_before_writing(aws):
    _write_silver("pollution", _pollution([(D1, 1, 10.0)]))
    _write_silver("tourist", _tourist([("Lviv", 1, D1)]))  # no weather table

    with pytest.raises(ValueError, match="weather"):
        gold.build_gold(**CONFIG)
    assert _gold_keys(aws) == []


def test_silver_without_rows_in_the_date_range_fails_before_writing(aws):
    _seed_silver()
    _write_silver("weather", _weather([(date(2022, 5, 1), 9, 4.0)]))

    with pytest.raises(ValueError, match="weather"):
        gold.build_gold(**CONFIG)
    assert _gold_keys(aws) == []


def test_no_tourist_row_for_the_city_in_the_range_fails_before_writing(aws):
    # Single days without tourists are allowed (NULL), but none at all means a broken source:
    # it must not silently blank the tourists/exposure columns of the whole table.
    _seed_silver()
    _write_silver("tourist", _tourist([("Kyiv", 30714, D1), ("Lviv", 5, date(2022, 5, 1))]))

    with pytest.raises(ValueError, match="tourist"):
        gold.build_gold(**CONFIG)
    assert _gold_keys(aws) == []


def test_foreign_location_in_silver_fails_before_writing(aws):
    _seed_silver()
    _write_silver("pollution", _pollution([(D1, 1, 10.0)], location="42 - Other street, Kyiv"))

    with pytest.raises(ValueError, match="location"):
        gold.build_gold(**CONFIG)
    assert _gold_keys(aws) == []


def test_repeated_measurement_in_silver_fails_before_writing(aws):
    _seed_silver()
    _write_silver("pollution", _pollution([(D1, 1, 10.0), (D1, 1, 12.0)]))

    with pytest.raises(ValueError, match="pollution"):
        gold.build_gold(**CONFIG)
    assert _gold_keys(aws) == []


def test_failed_run_keeps_the_previous_gold_table(aws):
    _seed_silver()
    gold.build_gold(**CONFIG)
    before = _gold_keys(aws)
    _write_silver("pollution", _pollution([(D1, 1, 10.0)], location="42 - Other street, Kyiv"))

    with pytest.raises(ValueError):
        gold.build_gold(**CONFIG)
    assert _gold_keys(aws) == before


# --- handler (configuration from the environment) ----------------------------------------------


def test_handler_reads_its_configuration_from_env(aws, monkeypatch):
    _seed_silver()
    env = {
        "DATA_LAKE_BUCKET": BUCKET,
        "SILVER_PREFIX": "silver",
        "GOLD_PREFIX": "gold",
        "GLUE_DATABASE": GOLD_DATABASE,
        "GOLD_TABLE": "city_daily",
        "CITY_LOCATION": LOCATION,
        "CITY": "Lviv",
        "COUNTRY": "Ukraine",
        "STATION_ID": "1979",
        "DATE_FROM": "2022-04-01",
        "DATE_TO": "2022-04-02",
    }
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    result = gold.handler({}, None)

    assert result["rows"] == 2
    table = _read_gold()
    assert set(table["station_id"]) == {1979}
    assert set(table["country"]) == {"Ukraine"}


@pytest.mark.parametrize("bad", ["", "abc", "-1", "1.5"])
def test_handler_rejects_a_station_id_that_is_not_a_positive_integer(aws, monkeypatch, bad):
    monkeypatch.setenv("STATION_ID", bad)

    with pytest.raises(ValueError, match="STATION_ID"):
        gold.station_id_from_env()
