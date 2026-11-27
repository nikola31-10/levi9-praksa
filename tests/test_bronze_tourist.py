import http.client
import http.server
import io
import json
import threading
import urllib.error
import urllib.parse

import boto3
import pytest
from botocore.exceptions import ClientError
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


@pytest.fixture
def sleeps(monkeypatch) -> list[float]:
    """Record backoff delays instead of actually sleeping."""
    delays = []
    monkeypatch.setattr(tourist.time, "sleep", delays.append)
    return delays


def _unavailable() -> urllib.error.HTTPError:
    return _http_error(503, "Service temporarily unavailable, try again")


def test_retries_server_error_with_backoff_then_succeeds(aws, monkeypatch, sleeps):
    api = _install(monkeypatch, FakeApi(_unavailable(), _unavailable(), _body()))

    result = _ingest(aws)

    assert result["status"] == "written"
    assert len(api.requests) == 3
    assert sleeps == [1, 2]
    assert aws[0].get_object(Bucket=BUCKET, Key=KEY)["Body"].read() == _body()


def test_gives_up_after_three_retries(aws, monkeypatch, sleeps):
    api = _install(monkeypatch, FakeApi(*[_unavailable() for _ in range(4)]))

    with pytest.raises(tourist.TouristApiError) as exc:
        _ingest(aws)

    assert exc.value.status == 503
    assert len(api.requests) == 4  # 1 call + 3 retries
    assert sleeps == [1, 2, 4]
    assert _keys(aws[0]) == []


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError("connection reset"),
        TimeoutError("timed out"),
        # urllib only wraps errors of the request in URLError; these come from the response.
        http.client.RemoteDisconnected("Remote end closed connection without response"),
        ConnectionResetError("connection reset by peer"),
        http.client.IncompleteRead(b"{", 100),
    ],
    ids=["network-error", "timeout", "remote-disconnected", "connection-reset", "incomplete-read"],
)
def test_retries_network_errors(aws, monkeypatch, sleeps, error):
    api = _install(monkeypatch, FakeApi(error, _body()))

    assert _ingest(aws)["status"] == "written"
    assert len(api.requests) == 2
    assert sleeps == [1]


def test_network_error_on_every_attempt_is_reported(aws, monkeypatch, sleeps):
    _install(monkeypatch, FakeApi(*[TimeoutError("timed out") for _ in range(4)]))

    with pytest.raises(tourist.TouristApiError) as exc:
        _ingest(aws)

    assert exc.value.status is None
    assert _keys(aws[0]) == []


def test_client_error_is_not_retried(aws, monkeypatch, sleeps):
    api = _install(monkeypatch, FakeApi(_http_error(400, "Parameter 'date' is required")))

    with pytest.raises(tourist.TouristApiError):
        _ingest(aws)

    assert len(api.requests) == 1
    assert sleeps == []


def _exception_texts(exc: BaseException) -> str:
    """str/repr of the exception and every exception chained to it."""
    texts = []
    while exc is not None:
        texts += [str(exc), repr(exc), repr(exc.args)]
        exc = exc.__cause__ or exc.__context__
    return "\n".join(texts)


@pytest.mark.parametrize(
    "responses",
    [
        [_body()],
        [_unavailable(), _body()],
        [_unavailable() for _ in range(4)],
        [TimeoutError("timed out") for _ in range(4)],
        [_http_error(400, "Parameter 'date' is required")],
        [b"not json"],
    ],
    ids=["success", "retry-success", "server-error", "network-error", "client-error", "bad-body"],
)
def test_token_is_never_logged_or_put_in_errors(
    aws, monkeypatch, sleeps, caplog, capsys, responses
):
    _install(monkeypatch, FakeApi(*responses))
    # Root at DEBUG, as if the Lambda log level were raised; botocore DEBUG would log the secret.
    caplog.set_level("DEBUG")

    try:
        _ingest(aws)
    except tourist.TouristApiError as err:
        assert TOKEN not in _exception_texts(err)

    assert caplog.records  # something was logged, so the check below is meaningful
    assert TOKEN not in caplog.text
    output = capsys.readouterr()
    assert TOKEN not in output.out + output.err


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


# --- Error body and dropped connection ---


def _serve(handler_cls) -> http.server.ThreadingHTTPServer:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_error_body_is_truncated(aws, monkeypatch, sleeps):
    huge = urllib.error.HTTPError(URL, 503, "Unavailable", {}, io.BytesIO(b"x" * 100_000))
    _install(monkeypatch, FakeApi(*[huge] * 4))

    with pytest.raises(tourist.TouristApiError) as exc:
        _ingest(aws)

    assert len(str(exc.value)) < 2 * tourist.MAX_ERROR_CHARS


class _DropConnection(http.server.BaseHTTPRequestHandler):
    """Closes the connection without any response on the first request, then answers 200."""

    calls = 0

    def do_GET(self):
        type(self).calls += 1
        if type(self).calls == 1:
            self.close_connection = True
            return  # no status line -> http.client.RemoteDisconnected on the client
        self.send_response(200)
        self.end_headers()
        self.wfile.write(_body())

    def log_message(self, *args):
        pass


def test_dropped_connection_is_retried_against_real_socket(sleeps):
    handler_cls = type("Drop", (_DropConnection,), {"calls": 0})
    server = _serve(handler_cls)
    try:
        body = tourist.fetch_estimate(DATE, TOKEN, url=f"http://127.0.0.1:{server.server_port}/")
    finally:
        server.shutdown()

    assert body == _body()
    assert handler_cls.calls == 2
    assert sleeps == [1]


# --- Event validation and skip check ---


def _set_env(monkeypatch) -> None:
    monkeypatch.setenv("TARGET_BUCKET", BUCKET)
    monkeypatch.setenv("BRONZE_PREFIX", BRONZE)
    monkeypatch.setenv("TOURIST_API_URL", URL)
    monkeypatch.setenv("TOURIST_SECRET_NAME", SECRET_ID)


@pytest.mark.parametrize(
    "event",
    [
        DATE,
        [DATE],
        None,
        {"date": DATE, "overwrite": "false"},
        {"date": DATE, "overwrite": 1},
        {"date": None},
        {"date": ""},
        {"overwrite": True},  # catch-up never overwrites: re-fetching every date needs a date
    ],
    ids=[
        "bare-string",
        "list",
        "none",
        "overwrite-string",
        "overwrite-int",
        "date-null",
        "date-empty",
        "overwrite-without-date",
    ],
)
def test_malformed_event_fails_before_calling_api(aws, monkeypatch, event):
    _set_env(monkeypatch)
    api = _install(monkeypatch, FakeApi(_body()))

    with pytest.raises(ValueError):
        tourist.handler(event, None)

    assert api.requests == []
    assert _keys(aws[0]) == []


def test_handler_overwrite_true_replaces_existing_file(aws, monkeypatch):
    _set_env(monkeypatch)
    aws[0].put_object(Bucket=BUCKET, Key=KEY, Body=b"old")
    _install(monkeypatch, FakeApi(_body()))

    assert tourist.handler({"date": DATE, "overwrite": True}, None)["status"] == "written"
    assert aws[0].get_object(Bucket=BUCKET, Key=KEY)["Body"].read() == _body()


class _ForbiddenHeadS3:
    """S3 client whose existence check is denied (e.g. missing s3:ListBucket -> 403)."""

    def head_object(self, **kwargs):
        raise ClientError({"Error": {"Code": "403", "Message": "Forbidden"}}, "HeadObject")

    def put_object(self, **kwargs):  # pragma: no cover - must never be reached
        raise AssertionError("must not write when the existence check failed")


def test_denied_existence_check_is_an_error_not_a_missing_file(aws, monkeypatch):
    api = _install(monkeypatch, FakeApi(_body()))

    with pytest.raises(ClientError):
        tourist.ingest_date(
            _ForbiddenHeadS3(),
            aws[1],
            date=DATE,
            bucket=BUCKET,
            bronze_prefix=BRONZE,
            url=URL,
            secret_id=SECRET_ID,
        )

    assert api.requests == []


# --- Catch-up mode: scheduled EventBridge event (no "date") ---

SOURCE_BUCKET = "source-bucket"
LOCATION = "1979 - Zelena 27, Lviv, Ukraine"

# What a scheduled aws_events.Rule sends to its Lambda target (no custom input).
SCHEDULED_EVENT = {
    "version": "0",
    "id": "53dc4d37-cffa-4f76-80c9-8b7d4a4d2eaa",
    "detail-type": "Scheduled Event",
    "source": "aws.events",
    "account": "000000000000",
    "time": "2026-11-28T06:00:00Z",
    "region": REGION,
    "resources": ["arn:aws:events:eu-north-1:000000000000:rule/bronze-schedule"],
    "detail": {},
}


@pytest.fixture
def source(aws, monkeypatch):
    """Source bucket with Lviv day folders (DD-MM-YYYY, unsorted) and a look-alike location."""
    s3, _ = aws
    s3.create_bucket(Bucket=SOURCE_BUCKET, CreateBucketConfiguration={"LocationConstraint": REGION})
    for folder in ("02-04-2022", "31-03-2022", "01-04-2022"):
        for hour in ("a", "b"):  # several files per day -> one date
            s3.put_object(
                Bucket=SOURCE_BUCKET, Key=f"pollution/{LOCATION}/{folder}/{hour}", Body=b""
            )
    # Must not be picked up: other location starting with the same text, other dataset.
    s3.put_object(Bucket=SOURCE_BUCKET, Key=f"pollution/{LOCATION} 2/15-04-2022/x", Body=b"")
    s3.put_object(Bucket=SOURCE_BUCKET, Key=f"weather/{LOCATION}/16-04-2022/x", Body=b"")
    _set_env(monkeypatch)
    monkeypatch.setenv("SOURCE_BUCKET", SOURCE_BUCKET)
    monkeypatch.setenv("CITY_LOCATION", LOCATION)
    return s3


def _tourist_key(date: str) -> str:
    return f"{BRONZE}/tourist/{date}.json"


def test_source_dates_are_unique_chronological_and_only_our_location(source):
    assert tourist.source_dates(source, SOURCE_BUCKET, LOCATION) == [
        "2022-03-31",
        "2022-04-01",
        "2022-04-02",
    ]


@pytest.mark.parametrize("event", [SCHEDULED_EVENT, {}], ids=["eventbridge", "empty"])
def test_event_without_date_fetches_only_missing_dates(source, monkeypatch, event):
    source.put_object(Bucket=BUCKET, Key=_tourist_key("2022-04-01"), Body=b"old")
    api = _install(monkeypatch, FakeApi(_body("2022-03-31"), _body("2022-04-02")))

    result = tourist.handler(event, None)

    assert result == {
        "dates": 3,
        "written": ["2022-03-31", "2022-04-02"],
        "skipped": 1,
        "failed": [],
    }
    assert [
        urllib.parse.parse_qs(urllib.parse.urlsplit(r.full_url).query)["date"] for r in api.requests
    ] == [
        ["2022-03-31"],
        ["2022-04-02"],
    ]
    get = source.get_object
    assert get(Bucket=BUCKET, Key=_tourist_key("2022-03-31"))["Body"].read() == _body("2022-03-31")
    assert get(Bucket=BUCKET, Key=_tourist_key("2022-04-02"))["Body"].read() == _body("2022-04-02")
    assert get(Bucket=BUCKET, Key=_tourist_key("2022-04-01"))["Body"].read() == b"old"


def test_catch_up_with_nothing_missing_does_not_read_the_token(source, monkeypatch):
    for date in ("2022-03-31", "2022-04-01", "2022-04-02"):
        source.put_object(Bucket=BUCKET, Key=_tourist_key(date), Body=b"old")
    api = _install(monkeypatch, FakeApi())
    monkeypatch.setattr(tourist, "get_token", lambda *a: pytest.fail("token must not be read"))

    result = tourist.handler(SCHEDULED_EVENT, None)

    assert result == {"dates": 3, "written": [], "skipped": 3, "failed": []}
    assert api.requests == []


def test_catch_up_reads_the_token_once(source, monkeypatch):
    calls = []
    real_get_token = tourist.get_token
    monkeypatch.setattr(tourist, "get_token", lambda *a: calls.append(a) or real_get_token(*a))
    _install(monkeypatch, FakeApi(*(_body(d) for d in ("2022-03-31", "2022-04-01", "2022-04-02"))))

    assert len(tourist.handler(SCHEDULED_EVENT, None)["written"]) == 3
    assert len(calls) == 1


def test_failing_date_does_not_stop_the_others_and_fails_the_run(
    source, monkeypatch, sleeps, caplog
):
    caplog.set_level("DEBUG")
    _install(
        monkeypatch,
        FakeApi(
            _body("2022-03-31"),
            *[_unavailable() for _ in range(4)],  # 2022-04-01 gives up after 4 attempts
            _body("2022-04-02"),
        ),
    )

    with pytest.raises(tourist.TouristApiError) as exc:
        tourist.handler(SCHEDULED_EVENT, None)

    assert "2022-04-01" in str(exc.value)
    assert "1 of 3" in str(exc.value)
    keys = _keys(source)
    assert _tourist_key("2022-03-31") in keys
    assert _tourist_key("2022-04-02") in keys
    assert _tourist_key("2022-04-01") not in keys
    assert TOKEN not in _exception_texts(exc.value)
    assert TOKEN not in caplog.text


def test_catch_up_without_source_dates_fails(source, monkeypatch):
    monkeypatch.setenv("CITY_LOCATION", "9999 - Nowhere")
    api = _install(monkeypatch, FakeApi())

    with pytest.raises(ValueError, match="no pollution dates"):
        tourist.handler(SCHEDULED_EVENT, None)

    assert api.requests == []


def test_date_event_does_not_need_source_config(aws, monkeypatch):
    """Manual {"date": ...} calls (and the backfill script) work exactly as before."""
    _set_env(monkeypatch)
    monkeypatch.delenv("SOURCE_BUCKET", raising=False)
    monkeypatch.delenv("CITY_LOCATION", raising=False)
    _install(monkeypatch, FakeApi(_body()))

    assert tourist.handler({"date": DATE}, None) == {"date": DATE, "key": KEY, "status": "written"}
