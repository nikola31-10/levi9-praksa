import awswrangler as wr
import boto3
import pandas as pd
import pytest
from moto import mock_aws

from silver_transform import handler as silver

REGION = "eu-north-1"
BUCKET = "data-lake-bucket"
DATABASE = "test_db"
LOCATION = "1979 - Zelena 27, Lviv, Ukraine"

HEADER = {
    "pollution": (
        "name,time_nano,time_date,location_latitude,location_longitude,location_name,"
        "measurement_pm10Atmo,measurement_pm25Atmo,measurement_pm100Atmo"
    ),
    "weather": (
        "name,time_nano,time_date,location_latitude,location_longitude,location_name,"
        "weather_temperature,weather_feelsLike,weather_pressure,weather_humidity,"
        "weather_dewPoint,weather_clouds,weather_windSpeed,weather_windDeg,weather_windGust"
    ),
}
COMMON = f'"{LOCATION}",{{nano}},{{date}},49.833325,24.039184,"Zelena 27, Lviv, Ukraine"'
# Derived, not typed by hand: a hand-typed epoch was once 20 minutes off and hid the next-day case.
HOUR_1 = pd.Timestamp("2022-04-01 00:07", tz="UTC").value
HOUR_2 = pd.Timestamp("2022-04-01 21:07", tz="UTC").value  # 2022-04-02 00:07 in Lviv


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
        boto3.client("glue", region_name=REGION).create_database(DatabaseInput={"Name": DATABASE})
        yield s3


def _put_bronze(s3, dataset: str, folder: str, delivered: str, values: str, nano: int) -> None:
    key = (
        f"bronze/{dataset}/{LOCATION}/{folder}/"
        f"levi9-hack9-{dataset}-firehose-2-{delivered}-0000aaaa-bbbb-cccc-dddd-eeeeffff0000"
    )
    row = COMMON.format(nano=nano, date="2022-04-01 02:07:00") + "," + values
    s3.put_object(Bucket=BUCKET, Key=key, Body=f"{HEADER[dataset]}\n{row}\n".encode())


def _bronze_weather(s3) -> None:
    """Hour 1 in two differing deliveries, hour 2 (next Lviv day) in one."""
    _put_bronze(
        s3, "weather", "01-04-2022", "2022-04-01-00-20-43",
        "5.68,2.12,995,97,5.24,100,5.14,69,11.24", HOUR_1,
    )  # fmt: skip
    _put_bronze(
        s3, "weather", "01-04-2022", "2022-04-01-00-50-43",
        "6.02,2.50,995,96,5.30,100,5.00,70,11.00", HOUR_1,
    )  # fmt: skip
    _put_bronze(
        s3, "weather", "01-04-2022", "2022-04-01-21-20-43",
        "3.10,1.00,1000,80,0.50,40,2.00,180,4.00", HOUR_2,
    )  # fmt: skip


def _bronze_pollution(s3) -> None:
    for delivered in ("2022-04-01-00-20-43", "2022-04-01-00-50-43"):
        _put_bronze(s3, "pollution", "01-04-2022", delivered, "None,28.43,40.4", HOUR_1)


def _run(s3, dataset: str) -> dict:
    return silver.transform_dataset(
        s3,
        bucket=BUCKET,
        location=LOCATION,
        dataset=dataset,
        bronze_prefix="bronze",
        silver_prefix="silver",
        database=DATABASE,
    )


def _silver_keys(s3, dataset: str) -> list[str]:
    listing = s3.list_objects_v2(Bucket=BUCKET, Prefix=f"silver/{dataset}/")
    return sorted(obj["Key"] for obj in listing.get("Contents", []))


def test_writes_parquet_partitioned_by_lviv_date(aws):
    _bronze_weather(aws)

    _run(aws, "weather")

    keys = _silver_keys(aws, "weather")
    assert keys, "no silver files written"
    assert all(key.endswith(".parquet") for key in keys)
    assert {key.split("/")[2] for key in keys} == {"date=2022-04-01", "date=2022-04-02"}


def test_silver_rows_are_deduplicated_and_typed(aws):
    _bronze_weather(aws)

    _run(aws, "weather")

    df = wr.s3.read_parquet(f"s3://{BUCKET}/silver/weather/", dataset=True)
    df = df.sort_values("time_nano").reset_index(drop=True)
    assert df["time_nano"].tolist() == [HOUR_1, HOUR_2]
    assert df["temperature"].tolist() == [6.02, 3.10]
    assert df["wind_speed_kmh"].tolist() == pytest.approx([18.0, 7.2])
    assert df["measured_at_iso"].tolist() == ["2022-04-01T00:07:00Z", "2022-04-01T21:07:00Z"]
    assert df["measured_at"].iloc[0] == pd.Timestamp("2022-04-01 00:07:00", tz="UTC")


def test_registers_glue_table_with_date_partition(aws):
    _bronze_weather(aws)

    _run(aws, "weather")

    table = boto3.client("glue", region_name=REGION).get_table(
        DatabaseName=DATABASE, Name="weather"
    )["Table"]
    columns = {c["Name"]: c["Type"] for c in table["StorageDescriptor"]["Columns"]}
    assert table["PartitionKeys"] == [{"Name": "date", "Type": "date"}]
    assert table["StorageDescriptor"]["Location"] == f"s3://{BUCKET}/silver/weather/"
    assert columns["time_nano"] == "bigint"
    assert columns["measured_at"] == "timestamp"
    assert columns["measured_at_iso"] == "string"
    assert columns["pressure"] == "bigint"
    assert columns["wind_speed_kmh"] == "double"
    assert "date" not in columns


def _glue_partitions(table: str) -> list[list[str]]:
    partitions = boto3.client("glue", region_name=REGION).get_partitions(
        DatabaseName=DATABASE, TableName=table
    )["Partitions"]
    return sorted(p["Values"] for p in partitions)


def test_registers_partitions_so_athena_needs_no_repair(aws):
    _bronze_weather(aws)

    _run(aws, "weather")

    assert _glue_partitions("weather") == [["2022-04-01"], ["2022-04-02"]]


def test_rerun_drops_partitions_that_left_bronze(aws):
    # Run 1 sees two Lviv days; run 2 only one. A stale date=2022-04-02 must not survive in S3
    # or in Glue (that would happen with mode="append" or "overwrite_partitions").
    _bronze_weather(aws)
    _run(aws, "weather")
    late_key = next(
        key
        for key in silver.list_keys(aws, BUCKET, "bronze/weather/")
        if "2022-04-01-21-20-43" in key
    )
    aws.delete_object(Bucket=BUCKET, Key=late_key)

    _run(aws, "weather")

    assert {key.split("/")[2] for key in _silver_keys(aws, "weather")} == {"date=2022-04-01"}
    assert _glue_partitions("weather") == [["2022-04-01"]]


def test_returns_summary_counts(aws):
    _bronze_weather(aws)

    summary = _run(aws, "weather")

    assert summary == {"files": 3, "rows": 2, "partitions": 2}


def test_rerun_replaces_silver_instead_of_appending(aws):
    _bronze_pollution(aws)

    _run(aws, "pollution")
    _run(aws, "pollution")

    df = wr.s3.read_parquet(f"s3://{BUCKET}/silver/pollution/", dataset=True)
    assert len(df) == 1


def test_empty_bronze_prefix_raises_and_writes_nothing(aws):
    with pytest.raises(ValueError, match="No bronze files"):
        _run(aws, "weather")

    assert _silver_keys(aws, "weather") == []


def test_other_locations_are_not_read(aws):
    _bronze_pollution(aws)
    aws.put_object(
        Bucket=BUCKET,
        Key=f"bronze/pollution/{LOCATION} Annex/01-04-2022/unexpected-name",
        Body=b"not,a,bronze,file\n",
    )

    summary = _run(aws, "pollution")

    assert summary["files"] == 2


def test_handler_processes_configured_datasets_from_env(aws, monkeypatch):
    _bronze_pollution(aws)
    _bronze_weather(aws)
    monkeypatch.setenv("DATA_LAKE_BUCKET", BUCKET)
    monkeypatch.setenv("CITY_LOCATION", LOCATION)
    monkeypatch.setenv("DATASETS", "pollution,weather")
    monkeypatch.setenv("BRONZE_PREFIX", "bronze")
    monkeypatch.setenv("SILVER_PREFIX", "silver")
    monkeypatch.setenv("GLUE_DATABASE", DATABASE)

    result = silver.handler({}, None)

    assert result == {
        "pollution": {"files": 2, "rows": 1, "partitions": 1},
        "weather": {"files": 3, "rows": 2, "partitions": 2},
    }


def test_s3_client_pool_fits_all_read_workers(aws):
    # Regression: the default pool (10) was smaller than READ_WORKERS (16), so the deployed
    # Lambda logged "Connection pool is full, discarding connection" and lost parallelism.
    client = silver.s3_client()

    assert client.meta.config.max_pool_connections >= silver.READ_WORKERS


def test_oversized_bronze_file_fails_before_silver_is_touched(aws):
    # Real bronze files are ~0.3-0.4 KB; a huge object (bad delivery) x 16 reader threads could
    # exhaust the Lambda's memory, so anything over the cap is rejected before reading it.
    _bronze_pollution(aws)
    _run(aws, "pollution")
    before = _silver_keys(aws, "pollution")
    aws.put_object(
        Bucket=BUCKET,
        Key=f"bronze/pollution/{LOCATION}/02-04-2022/levi9-hack9-pollution-firehose-2-"
        "2022-04-02-00-20-43-0000aaaa-bbbb-cccc-dddd-eeeeffff0000",
        Body=b"x" * (silver.MAX_BRONZE_OBJECT_BYTES + 1),
    )

    with pytest.raises(ValueError, match="too large"):
        _run(aws, "pollution")

    assert _silver_keys(aws, "pollution") == before
