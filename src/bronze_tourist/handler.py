"""Fetch Tourist estimation API responses and store them in the bronze layer.

Events:
    {"date": "YYYY-MM-DD", "overwrite": false}   one date (manual call, backfill script)
    any object without "date"                   catch-up (e.g. the daily EventBridge scheduled
                                                event): every pollution day of the city in the
                                                source bucket that has no tourist file yet
Bronze layout:  s3://<TARGET_BUCKET>/<BRONZE_PREFIX>/tourist/<YYYY-MM-DD>.json

The response body is stored unchanged (all cities) after a sanity check that it is the JSON answer
for the requested date. A file that already exists is skipped unless "overwrite" is true (single
date only), so repeated runs are safe. In catch-up mode a date whose API call fails does not stop
the others; the run fails at the end, listing the failed dates.

The API bearer token is read from Secrets Manager at runtime. It is never logged and never stored
in an environment variable.

Configuration comes from environment variables (set by the CDK stack):
    TARGET_BUCKET        data lake bucket
    BRONZE_PREFIX        bronze layer prefix, e.g. "bronze"
    TOURIST_API_URL      Tourist estimation API endpoint
    TOURIST_SECRET_NAME  Secrets Manager secret holding the token (the name is not a secret)
    SOURCE_BUCKET        bucket with the raw data (catch-up only; listed, never read or written)
    CITY_LOCATION        location folder of the city (catch-up only)
"""

import http.client
import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)
# At DEBUG, botocore.parsers logs raw response bodies, i.e. the GetSecretValue SecretString.
# Pin botocore to INFO so raising the Lambda/root log level can never leak the token.
logging.getLogger("botocore").setLevel(logging.INFO)

DATE_FORMAT = "%Y-%m-%d"
HTTP_TIMEOUT_SECONDS = 10
MAX_ATTEMPTS = 4  # 1 call + 3 retries
MAX_ERROR_CHARS = 200  # API error text kept in exceptions and logs


class TouristApiError(Exception):
    """The API call failed or returned an unexpected response (never contains the token)."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def _error_text(raw: bytes) -> str:
    """API error body, truncated for logs and exceptions."""
    text = raw.decode(errors="replace")
    return text if len(text) <= MAX_ERROR_CHARS else f"{text[:MAX_ERROR_CHARS]}..."


def parse_date(value) -> str:
    """Return the date if it is a valid YYYY-MM-DD string, otherwise raise ValueError."""
    if not isinstance(value, str):
        raise ValueError(f"date must be a YYYY-MM-DD string, got {type(value).__name__}")
    # strptime alone also accepts "2022-4-1", so require the canonical form.
    if datetime.strptime(value, DATE_FORMAT).strftime(DATE_FORMAT) != value:
        raise ValueError(f"date must be in YYYY-MM-DD format, got {value!r}")
    return value


def parse_event(event) -> tuple[str | None, bool]:
    """Return (date, overwrite); date is None (catch-up) when the event has no "date" key.

    A "date" key with an invalid value still raises ValueError, as does "overwrite" without a date.
    """
    if not isinstance(event, dict):
        raise ValueError('event must be a JSON object like {"date": "YYYY-MM-DD"}')
    overwrite = event.get("overwrite", False)
    # Strict bool: a string such as "false" must not turn overwriting on.
    if not isinstance(overwrite, bool):
        raise ValueError("overwrite must be true or false")
    if "date" not in event:
        if overwrite:
            raise ValueError("overwrite needs a date; catch-up never overwrites")
        return None, False
    return parse_date(event["date"]), overwrite


def get_token(secrets, secret_id: str) -> str:
    return secrets.get_secret_value(SecretId=secret_id)["SecretString"].strip()


def fetch_estimate(date: str, token: str, *, url: str, attempts: int = MAX_ATTEMPTS) -> bytes:
    """GET the raw API response body for the date.

    The API randomly answers 503, so server errors, timeouts and network errors are retried
    with exponential backoff (1 s, 2 s, 4 s). Client errors (4xx) are not retried. Log lines and
    errors only carry the date, attempt, status and a truncated API message, never the request or
    token.
    """
    request = urllib.request.Request(
        f"{url}?{urllib.parse.urlencode({'date': date})}",
        headers={"Authorization": f"Bearer {token}"},
    )
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
                return response.read()
        except urllib.error.HTTPError as err:
            message = _error_text(err.read(MAX_ERROR_CHARS * 4))
            error = TouristApiError(f"Tourist API returned {err.code}: {message}", err.code)
            if err.code < 500:
                raise error from None
        # URLError only covers sending the request; a dropped connection while reading the
        # response surfaces as a bare OSError (e.g. RemoteDisconnected) or HTTPException
        # (e.g. IncompleteRead). TimeoutError is an OSError too.
        except (urllib.error.URLError, OSError, http.client.HTTPException) as err:
            error = TouristApiError(f"Tourist API request failed: {type(err).__name__}")

        if attempt == attempts:
            raise TouristApiError(f"{error} (gave up after {attempts} attempts)", error.status)
        delay = 2 ** (attempt - 1)
        logger.warning("%s: %s, retrying in %ss (%d/%d)", date, error, delay, attempt, attempts)
        time.sleep(delay)
    raise AssertionError("unreachable")


def validate(body: bytes, date: str) -> None:
    """Check that the body is the API's JSON answer for the requested date."""
    try:
        data = json.loads(body)
    except ValueError:
        raise TouristApiError("Tourist API response is not valid JSON") from None
    if not isinstance(data, dict) or data.get("for_date") != date:
        raise TouristApiError(f"Tourist API response is not for date {date}")
    if not isinstance(data.get("info"), list):
        raise TouristApiError("Tourist API response has no 'info' list")


def _exists(s3, bucket: str, key: str) -> bool:
    try:
        s3.head_object(Bucket=bucket, Key=key)
    except ClientError as err:
        if err.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            return False
        raise
    return True


def ingest_date(
    s3,
    secrets,
    *,
    date,
    bucket: str,
    bronze_prefix: str,
    url: str,
    secret_id: str,
    overwrite: bool = False,
) -> dict[str, str]:
    """Store the API response for the date in bronze; return the date, key and status."""
    date = parse_date(date)
    key = f"{bronze_prefix}/tourist/{date}.json"
    if not overwrite and _exists(s3, bucket, key):
        logger.info("%s: skipped, %s already exists", date, key)
        return {"date": date, "key": key, "status": "skipped"}

    _fetch_and_store(
        s3, date=date, key=key, bucket=bucket, url=url, token=get_token(secrets, secret_id)
    )
    return {"date": date, "key": key, "status": "written"}


def _fetch_and_store(s3, *, date: str, key: str, bucket: str, url: str, token: str) -> None:
    logger.info("%s: fetching tourist estimate", date)
    body = fetch_estimate(date, token, url=url)
    validate(body, date)
    s3.put_object(Bucket=bucket, Key=key, Body=body, ContentType="application/json")
    logger.info("%s: written to %s", date, key)


def source_dates(s3, source_bucket: str, location: str) -> list[str]:
    """Unique YYYY-MM-DD dates of the day folders under pollution/<location>/ of the source."""
    # Trailing slash: must not match other locations that start with the same text.
    prefix = f"pollution/{location}/"
    paginator = s3.get_paginator("list_objects_v2")
    folders = {
        common["Prefix"][len(prefix) :].rstrip("/")
        for page in paginator.paginate(Bucket=source_bucket, Prefix=prefix, Delimiter="/")
        for common in page.get("CommonPrefixes", [])
    }
    # DD-MM-YYYY sorts wrongly as text; strptime raises ValueError for any other folder name.
    return sorted(datetime.strptime(f, "%d-%m-%Y").date().isoformat() for f in folders)


def catch_up(
    s3,
    secrets,
    *,
    source_bucket: str,
    location: str,
    bucket: str,
    bronze_prefix: str,
    url: str,
    secret_id: str,
) -> dict:
    """Fetch every source pollution date that has no bronze tourist file yet.

    The dates come from the source bucket, not from bronze/pollution/, because the bronze ingest
    starts at the same time and may not have copied them yet. A failing date does not stop the
    others; the run raises at the end so the failure is visible (and a retry fetches only what is
    still missing).
    """
    dates = source_dates(s3, source_bucket, location)
    if not dates:
        raise ValueError(f"no pollution dates under s3://{source_bucket}/pollution/{location}/")

    token = None  # read once, and only if something is missing
    written, failed, skipped = [], [], 0
    for date in dates:
        key = f"{bronze_prefix}/tourist/{date}.json"
        if _exists(s3, bucket, key):
            skipped += 1
            continue
        token = token or get_token(secrets, secret_id)
        try:
            _fetch_and_store(s3, date=date, key=key, bucket=bucket, url=url, token=token)
        except TouristApiError as err:
            logger.error("%s: %s", date, err)
            failed.append(f"{date}: {err}")
            continue
        written.append(date)

    logger.info(
        "catch-up: dates=%d written=%d skipped=%d failed=%d",
        len(dates),
        len(written),
        skipped,
        len(failed),
    )
    if failed:
        raise TouristApiError(
            f"tourist catch-up failed for {len(failed)} of {len(dates)} dates: " + "; ".join(failed)
        )
    return {"dates": len(dates), "written": written, "skipped": skipped, "failed": failed}


def handler(event, context):
    date, overwrite = parse_event(event)
    s3 = boto3.client("s3")
    secrets = boto3.client("secretsmanager")
    config = {
        "bucket": os.environ["TARGET_BUCKET"],
        "bronze_prefix": os.environ["BRONZE_PREFIX"],
        "url": os.environ["TOURIST_API_URL"],
        "secret_id": os.environ["TOURIST_SECRET_NAME"],
    }
    if date is None:
        return catch_up(
            s3,
            secrets,
            source_bucket=os.environ["SOURCE_BUCKET"],
            location=os.environ["CITY_LOCATION"],
            **config,
        )
    return ingest_date(s3, secrets, date=date, overwrite=overwrite, **config)
