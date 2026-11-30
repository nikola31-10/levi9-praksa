import boto3
import pytest
from moto import mock_aws

from bronze_ingest import handler as ingest

REGION = "eu-north-1"
SOURCE = "source-bucket"
TARGET = "data-lake-bucket"
LOCATION = "1979 - Zelena 27, Lviv, Ukraine"
FOLDERS = ["pollution", "weather"]
BRONZE = "bronze"


def _key(folder: str, n: int, location: str = LOCATION) -> str:
    return f"{folder}/{location}/01-04-2022/levi9-hack9-{folder}-firehose-2-{n:04d}"


@pytest.fixture
def s3(monkeypatch):
    # Fake credentials so nothing can ever reach a real AWS account.
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        client = boto3.client("s3", region_name=REGION)
        for bucket in (SOURCE, TARGET):
            client.create_bucket(
                Bucket=bucket, CreateBucketConfiguration={"LocationConstraint": REGION}
            )
        yield client


def _put(s3, bucket: str, key: str, body: bytes) -> None:
    s3.put_object(Bucket=bucket, Key=key, Body=body)


def _get(s3, bucket: str, key: str) -> bytes:
    return s3.get_object(Bucket=bucket, Key=key)["Body"].read()


def _run(s3) -> dict:
    return ingest.copy_to_bronze(
        s3,
        source_bucket=SOURCE,
        target_bucket=TARGET,
        location=LOCATION,
        folders=FOLDERS,
        bronze_prefix=BRONZE,
    )


def test_copies_city_files_with_identical_content(s3):
    files = {_key(folder, n): f"{folder},{n}\n1,2\n".encode() for folder in FOLDERS for n in (1, 2)}
    for key, body in files.items():
        _put(s3, SOURCE, key, body)

    summary = _run(s3)

    assert summary == {
        "pollution": {"copied": 2, "skipped": 0},
        "weather": {"copied": 2, "skipped": 0},
    }
    for key, body in files.items():
        assert _get(s3, TARGET, f"{BRONZE}/{key}") == body


def test_ignores_other_locations_and_datasets(s3):
    _put(s3, SOURCE, _key("pollution", 1), b"lviv")
    _put(s3, SOURCE, _key("pollution", 2, location="1000 - Other street, Kyiv, Ukraine"), b"x")
    # Same text plus a suffix: only matched if the prefix lacked its trailing slash.
    _put(s3, SOURCE, _key("pollution", 3, location=f"{LOCATION} 2"), b"x")
    _put(s3, SOURCE, _key("pollution-reduced", 4), b"x")

    summary = _run(s3)

    assert summary["pollution"] == {"copied": 1, "skipped": 0}
    assert ingest.list_keys(s3, TARGET, "") == [f"{BRONZE}/{_key('pollution', 1)}"]


def test_skips_existing_bronze_file_without_overwriting(s3):
    _put(s3, SOURCE, _key("weather", 1), b"new")
    _put(s3, SOURCE, _key("weather", 2), b"new")
    _put(s3, TARGET, f"{BRONZE}/{_key('weather', 1)}", b"already in bronze")

    summary = _run(s3)

    assert summary["weather"] == {"copied": 1, "skipped": 1}
    assert _get(s3, TARGET, f"{BRONZE}/{_key('weather', 1)}") == b"already in bronze"
    assert _get(s3, TARGET, f"{BRONZE}/{_key('weather', 2)}") == b"new"


def test_second_run_skips_everything(s3):
    for folder in FOLDERS:
        _put(s3, SOURCE, _key(folder, 1), b"data")

    _run(s3)
    summary = _run(s3)

    assert summary == {folder: {"copied": 0, "skipped": 1} for folder in FOLDERS}


def test_copies_more_than_one_listing_page(s3):
    total = 1001  # list_objects_v2 returns at most 1000 keys per page
    for n in range(total):
        _put(s3, SOURCE, _key("pollution", n), b"x")

    summary = _run(s3)

    assert summary["pollution"] == {"copied": total, "skipped": 0}
    assert len(ingest.list_keys(s3, TARGET, f"{BRONZE}/pollution/")) == total


def test_handler_reads_config_from_environment(s3, monkeypatch, scheduled_event):
    # Started by the daily EventBridge rule: the handler ignores the event.
    _put(s3, SOURCE, _key("pollution", 1), b"x")
    _put(s3, SOURCE, _key("weather", 1), b"x")
    monkeypatch.setenv("SOURCE_BUCKET", SOURCE)
    monkeypatch.setenv("TARGET_BUCKET", TARGET)
    monkeypatch.setenv("CITY_LOCATION", LOCATION)
    monkeypatch.setenv("SOURCE_FOLDERS", "pollution, weather")
    monkeypatch.setenv("BRONZE_PREFIX", BRONZE)

    summary = ingest.handler(scheduled_event, None)

    assert summary == {folder: {"copied": 1, "skipped": 0} for folder in FOLDERS}


def test_handler_fails_fast_without_config(s3, monkeypatch):
    for name in ("SOURCE_BUCKET", "TARGET_BUCKET", "CITY_LOCATION", "BRONZE_PREFIX"):
        monkeypatch.setenv(name, "x")
    monkeypatch.delenv("SOURCE_FOLDERS", raising=False)

    with pytest.raises(KeyError, match="SOURCE_FOLDERS"):
        ingest.handler({}, None)
