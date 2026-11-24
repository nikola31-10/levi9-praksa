import io
import json
import urllib.error
import urllib.parse

import boto3
import pytest
from moto import mock_aws

from bronze_tourist import handler as tourist

REGION = "eu-north-1"
BUCKET = "data-lake-bucket"
BRONZE = "bronze"
URL = "https://tourist.example.test/"
SECRET_ID = "tourist_estimate_token"
TOKEN = "test-token-0123456789"  # fake value, only exists inside the moto mock
DATE = "2022-04-01"
KEY = f"{BRONZE}/tourist/{DATE}.json"


def _body(date: str = DATE) -> bytes:
    # Same shape as the real API (docs/data-profile.md), incl. a non-ASCII city name.
    return json.dumps(
        {
            "for_date": date,
            "info": [
                {"name": "Iași", "estimated_no_people": 12369},
                {"name": "Lviv", "estimated_no_people": 19709},
            ],
        },
        ensure_ascii=False,
    ).encode()


class FakeApi:
    """Stands in for urllib.request.urlopen; records every request it receives."""

    def __init__(self, *responses):
        # Each response is bytes (HTTP 200 body) or an exception to raise.
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return io.BytesIO(response)


def _http_error(code: int, message: str) -> urllib.error.HTTPError:
    body = io.BytesIO(json.dumps({"message": message}).encode())
    return urllib.error.HTTPError(URL, code, message, {}, body)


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
        secrets = boto3.client("secretsmanager", region_name=REGION)
        secrets.create_secret(Name=SECRET_ID, SecretString=TOKEN)
        yield s3, secrets


def _install(monkeypatch, api: FakeApi) -> FakeApi:
    monkeypatch.setattr(tourist.urllib.request, "urlopen", api)
    return api


def _ingest(aws, **kwargs) -> dict:
    s3, secrets = aws
    params = {
        "date": DATE,
        "bucket": BUCKET,
        "bronze_prefix": BRONZE,
        "url": URL,
        "secret_id": SECRET_ID,
    }
    params.update(kwargs)
    return tourist.ingest_date(s3, secrets, **params)


def _keys(s3) -> list[str]:
    return [obj["Key"] for obj in s3.list_objects_v2(Bucket=BUCKET).get("Contents", [])]


def test_writes_raw_response_to_bronze(aws, monkeypatch):
    _install(monkeypatch, FakeApi(_body()))

    result = _ingest(aws)

    s3, _ = aws
    obj = s3.get_object(Bucket=BUCKET, Key=KEY)
    assert obj["Body"].read() == _body()  # bytes unchanged
    assert obj["ContentType"] == "application/json"
    assert result == {"date": DATE, "key": KEY, "status": "written"}


def test_calls_api_with_date_query_and_bearer_token(aws, monkeypatch):
    api = _install(monkeypatch, FakeApi(_body()))

    _ingest(aws)

    [request] = api.requests
    assert request.get_method() == "GET"
    parsed = urllib.parse.urlsplit(request.full_url)
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == URL
    assert urllib.parse.parse_qs(parsed.query) == {"date": [DATE]}
    assert request.get_header("Authorization") == f"Bearer {TOKEN}"


def test_existing_file_is_skipped_without_calling_api(aws, monkeypatch):
    s3, _ = aws
    s3.put_object(Bucket=BUCKET, Key=KEY, Body=b"old")
    api = _install(monkeypatch, FakeApi())

    result = _ingest(aws)

    assert result["status"] == "skipped"
    assert api.requests == []
    assert s3.get_object(Bucket=BUCKET, Key=KEY)["Body"].read() == b"old"


def test_overwrite_replaces_existing_file(aws, monkeypatch):
    s3, _ = aws
    s3.put_object(Bucket=BUCKET, Key=KEY, Body=b"old")
    _install(monkeypatch, FakeApi(_body()))

    result = _ingest(aws, overwrite=True)

    assert result["status"] == "written"
    assert s3.get_object(Bucket=BUCKET, Key=KEY)["Body"].read() == _body()


@pytest.mark.parametrize("bad", ["01-04-2022", "2022-13-01", "2022-4-1", "", None, "2022-04-01x"])
def test_invalid_date_fails_before_calling_api(aws, monkeypatch, bad):
    api = _install(monkeypatch, FakeApi())

    with pytest.raises(ValueError):
        _ingest(aws, date=bad)

    assert api.requests == []
    assert _keys(aws[0]) == []


@pytest.mark.parametrize(
    "body",
    [b"not json", _body("2022-04-02"), json.dumps({"for_date": DATE}).encode()],
    ids=["not-json", "wrong-for-date", "missing-info"],
)
def test_unexpected_response_is_not_written(aws, monkeypatch, body):
    _install(monkeypatch, FakeApi(body))

    with pytest.raises(tourist.TouristApiError):
        _ingest(aws)

    assert _keys(aws[0]) == []


def test_client_error_is_reported_and_not_written(aws, monkeypatch):
    _install(monkeypatch, FakeApi(_http_error(400, "Parameter 'date' is required")))

    with pytest.raises(tourist.TouristApiError) as exc:
        _ingest(aws)

    assert exc.value.status == 400
    assert _keys(aws[0]) == []


def test_handler_reads_config_from_environment(aws, monkeypatch):
    monkeypatch.setenv("TARGET_BUCKET", BUCKET)
    monkeypatch.setenv("BRONZE_PREFIX", BRONZE)
    monkeypatch.setenv("TOURIST_API_URL", URL)
    monkeypatch.setenv("TOURIST_SECRET_NAME", SECRET_ID)
    _install(monkeypatch, FakeApi(_body()))

    result = tourist.handler({"date": DATE}, None)

    assert result == {"date": DATE, "key": KEY, "status": "written"}


def test_handler_without_config_fails(aws, monkeypatch):
    for name in ("TARGET_BUCKET", "BRONZE_PREFIX", "TOURIST_API_URL", "TOURIST_SECRET_NAME"):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(KeyError):
        tourist.handler({"date": DATE}, None)


def test_handler_without_date_fails(aws, monkeypatch):
    monkeypatch.setenv("TARGET_BUCKET", BUCKET)
    monkeypatch.setenv("BRONZE_PREFIX", BRONZE)
    monkeypatch.setenv("TOURIST_API_URL", URL)
    monkeypatch.setenv("TOURIST_SECRET_NAME", SECRET_ID)
    api = _install(monkeypatch, FakeApi())

    with pytest.raises(ValueError):
        tourist.handler({}, None)

    assert api.requests == []
