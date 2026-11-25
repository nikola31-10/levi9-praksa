import io
import json
from datetime import date, timedelta

import boto3
import pytest
from botocore.exceptions import ClientError, ReadTimeoutError
from moto import mock_aws

import backfill_tourist as backfill

REGION = "eu-north-1"
BUCKET = "data-lake-bucket"
FUNCTION = "NikolaDataLakeStack-BronzeTouristFunction"
LOCATION = "1979 - Zelena 27, Lviv, Ukraine"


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
        client.create_bucket(
            Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": REGION}
        )
        yield client


def _put(s3, folder: str, day: str, n: int = 1, location: str = LOCATION) -> None:
    key = f"bronze/{folder}/{location}/{day}/levi9-hack9-{folder}-firehose-2-{n:04d}"
    s3.put_object(Bucket=BUCKET, Key=key, Body=b"h\nv\n")


class FakeCloudFormation:
    def __init__(self, outputs: dict[str, str]):
        self.outputs = outputs
        self.calls = []

    def describe_stacks(self, StackName):
        self.calls.append(StackName)
        outputs = [{"OutputKey": k, "OutputValue": v} for k, v in self.outputs.items()]
        return {"Stacks": [{"StackName": StackName, "Outputs": outputs}]}


class FakeLambda:
    """Answers invoke() like the real client; `failures` maps a date to an error message."""

    def __init__(self, status: str = "written", failures: dict[str, str] | None = None):
        self.status = status
        self.failures = failures or {}
        self.calls = []

    def invoke(self, **kwargs):
        self.calls.append(kwargs)
        day = json.loads(kwargs["Payload"])["date"]
        if day in self.failures:
            payload = {"errorMessage": self.failures[day], "errorType": "TouristApiError"}
            return {"StatusCode": 200, "FunctionError": "Unhandled", "Payload": _stream(payload)}
        payload = {"date": day, "key": f"bronze/tourist/{day}.json", "status": self.status}
        return {"StatusCode": 200, "Payload": _stream(payload)}


def _stream(payload: dict) -> io.BytesIO:
    return io.BytesIO(json.dumps(payload).encode())


def _outputs() -> dict[str, str]:
    return {"DataLakeBucketName": BUCKET, "BronzeTouristFunctionName": FUNCTION}


def _run(s3, argv, *, lam=None, cfn=None) -> int:
    return backfill.run(
        argv,
        cfn=cfn or FakeCloudFormation(_outputs()),
        s3=s3,
        lambda_client=lam if lam is not None else FakeLambda(),
    )


# --- pollution_dates ---


def test_dates_are_unique_iso_and_chronological(s3):
    # Lexicographic DD-MM-YYYY order would put 01-04 before 30-03.
    for day in ("01-04-2022", "30-03-2022", "31-03-2022", "01-05-2022"):
        _put(s3, "pollution", day, 1)
        _put(s3, "pollution", day, 2)  # several files per day -> one date

    dates = backfill.pollution_dates(s3, BUCKET, LOCATION)

    assert dates == ["2022-03-30", "2022-03-31", "2022-04-01", "2022-05-01"]


def test_dates_ignore_other_locations_and_datasets(s3):
    _put(s3, "pollution", "01-04-2022")
    _put(s3, "pollution", "02-04-2022", location=f"{LOCATION} 2")  # same text prefix
    _put(s3, "pollution", "03-04-2022", location="1980 - Other, Kyiv, Ukraine")
    _put(s3, "weather", "04-04-2022")

    assert backfill.pollution_dates(s3, BUCKET, LOCATION) == ["2022-04-01"]


def test_dates_are_listed_across_pages(s3):
    days = [date(2020, 1, 1) + timedelta(days=i) for i in range(1001)]  # > 1000 per page
    for day in days:
        _put(s3, "pollution", day.strftime("%d-%m-%Y"))

    dates = backfill.pollution_dates(s3, BUCKET, LOCATION)

    assert dates == [day.isoformat() for day in days]


def test_unexpected_folder_name_fails(s3):
    _put(s3, "pollution", "2022-04-01")

    with pytest.raises(ValueError):
        backfill.pollution_dates(s3, BUCKET, LOCATION)


# --- run ---


def test_dry_run_lists_dates_without_invoking(s3, capsys):
    _put(s3, "pollution", "30-03-2022")
    _put(s3, "pollution", "01-04-2022")
    lam = FakeLambda()

    assert _run(s3, [], lam=lam) == 0

    assert lam.calls == []
    out = capsys.readouterr().out
    assert "2022-03-30" in out and "2022-04-01" in out
    assert "dry run" in out.lower()


def test_run_invokes_lambda_once_per_date_synchronously(s3):
    _put(s3, "pollution", "31-03-2022")
    _put(s3, "pollution", "30-03-2022")
    lam = FakeLambda()

    assert _run(s3, ["--run"], lam=lam) == 0

    assert [json.loads(c["Payload"]) for c in lam.calls] == [
        {"date": "2022-03-30"},
        {"date": "2022-03-31"},
    ]
    assert {c["FunctionName"] for c in lam.calls} == {FUNCTION}
    assert {c["InvocationType"] for c in lam.calls} == {"RequestResponse"}


def test_run_reads_bucket_and_function_from_stack_outputs(s3):
    _put(s3, "pollution", "01-04-2022")
    cfn = FakeCloudFormation(_outputs())
    lam = FakeLambda()

    _run(s3, ["--run", "--stack", "OtherStack"], lam=lam, cfn=cfn)

    assert cfn.calls == ["OtherStack"]
    assert lam.calls[0]["FunctionName"] == FUNCTION


def test_run_prints_summary(s3, capsys):
    _put(s3, "pollution", "01-04-2022")
    _put(s3, "pollution", "02-04-2022")

    _run(s3, ["--run"], lam=FakeLambda(status="skipped"))

    out = capsys.readouterr().out
    assert "written=0 skipped=2 failed=0" in out


def test_failed_date_is_reported_and_others_continue(s3, capsys):
    for day in ("01-04-2022", "02-04-2022", "03-04-2022"):
        _put(s3, "pollution", day)
    lam = FakeLambda(failures={"2022-04-02": "Tourist API returned 503 (gave up after 4 attempts)"})

    assert _run(s3, ["--run"], lam=lam) == 1

    assert len(lam.calls) == 3
    out = capsys.readouterr().out
    assert "written=2 skipped=0 failed=1" in out
    assert "2022-04-02" in out and "gave up after 4 attempts" in out


def test_no_dates_is_an_error(s3, capsys):
    lam = FakeLambda()

    assert _run(s3, ["--run"], lam=lam) == 1

    assert lam.calls == []


def test_missing_stack_output_fails(s3):
    cfn = FakeCloudFormation({"DataLakeBucketName": BUCKET})  # tourist Lambda not deployed

    with pytest.raises(SystemExit, match="BronzeTouristFunctionName"):
        _run(s3, ["--run"], cfn=cfn)


def test_lambda_client_waits_longer_than_the_function_timeout():
    # Tourist Lambda timeout is 90 s; botocore's default 60 s read timeout would cut it off.
    assert backfill.LAMBDA_CLIENT_CONFIG.read_timeout > 90
    assert backfill.LAMBDA_CLIENT_CONFIG.retries == {"total_max_attempts": 1}


class RaisingLambda(FakeLambda):
    """invoke() itself raises for some dates (throttling, client timeout, ...)."""

    def __init__(self, raises: dict[str, Exception]):
        super().__init__()
        self.raises = raises

    def invoke(self, **kwargs):
        day = json.loads(kwargs["Payload"])["date"]
        if day in self.raises:
            self.calls.append(kwargs)
            raise self.raises[day]
        return super().invoke(**kwargs)


@pytest.mark.parametrize(
    "error",
    [
        ClientError(
            {"Error": {"Code": "TooManyRequestsException", "Message": "Rate exceeded"}}, "Invoke"
        ),
        ReadTimeoutError(endpoint_url="https://lambda.eu-north-1.amazonaws.com"),
    ],
    ids=["throttled", "read-timeout"],
)
def test_invoke_exception_is_reported_and_others_continue(s3, capsys, error):
    for day in ("01-04-2022", "02-04-2022", "03-04-2022"):
        _put(s3, "pollution", day)
    lam = RaisingLambda({"2022-04-02": error})

    assert _run(s3, ["--run"], lam=lam) == 1

    assert len(lam.calls) == 3
    out = capsys.readouterr().out
    assert "written=2 skipped=0 failed=1" in out
    assert "2022-04-02  failed" in out and type(error).__name__ in out


def test_unexpected_payload_is_reported_as_failed(s3, capsys):
    _put(s3, "pollution", "01-04-2022")
    lam = FakeLambda()
    lam.invoke = lambda **kwargs: {"StatusCode": 200, "Payload": _stream({"unexpected": True})}

    assert _run(s3, ["--run"], lam=lam) == 1

    assert "written=0 skipped=0 failed=1" in capsys.readouterr().out
