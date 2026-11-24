"""Fetch the Tourist estimation API response for one date and store it in the bronze layer.

Event:          {"date": "YYYY-MM-DD", "overwrite": false}
Bronze layout:  s3://<TARGET_BUCKET>/<BRONZE_PREFIX>/tourist/<YYYY-MM-DD>.json

The response body is stored unchanged (all cities) after a sanity check that it is the JSON answer
for the requested date. A file that already exists is skipped unless "overwrite" is true, so
repeated runs (e.g. a backfill) are safe.

The API bearer token is read from Secrets Manager at runtime. It is never logged, never put into an
exception message and never stored in an environment variable.

Configuration comes from environment variables (set by the CDK stack):
    TARGET_BUCKET        data lake bucket
    BRONZE_PREFIX        bronze layer prefix, e.g. "bronze"
    TOURIST_API_URL      Tourist estimation API endpoint
    TOURIST_SECRET_NAME  Secrets Manager secret holding the token (the name is not a secret)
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
MAX_BODY_BYTES = 1024 * 1024  # a real answer is ~250 bytes; caps memory use on a bad response
MAX_ERROR_CHARS = 200  # API error text kept in exceptions and logs


class TouristApiError(Exception):
    """The API call failed or returned an unexpected response (never contains the token)."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: urllib would re-send the Authorization header to any new host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # the 3xx then surfaces as an HTTPError


_OPENER = urllib.request.build_opener(_NoRedirect)


def _open(request: urllib.request.Request, timeout: float):
    return _OPENER.open(request, timeout=timeout)


def _error_text(raw: bytes, token: str) -> str:
    """API error body, safe for logs: token redacted (in case the API echoes it), truncated."""
    text = raw.decode(errors="replace").replace(token, "***")
    return text if len(text) <= MAX_ERROR_CHARS else f"{text[:MAX_ERROR_CHARS]}..."


def require_https(url: str) -> str:
    if urllib.parse.urlsplit(url).scheme != "https":
        raise ValueError("TOURIST_API_URL must be an https:// URL")
    return url


def parse_date(value) -> str:
    """Return the date if it is a valid YYYY-MM-DD string, otherwise raise ValueError."""
    if not isinstance(value, str):
        raise ValueError(f"date must be a YYYY-MM-DD string, got {type(value).__name__}")
    # strptime alone also accepts "2022-4-1", so require the canonical form.
    if datetime.strptime(value, DATE_FORMAT).strftime(DATE_FORMAT) != value:
        raise ValueError(f"date must be in YYYY-MM-DD format, got {value!r}")
    return value


def parse_event(event) -> tuple[str, bool]:
    """Return (date, overwrite) from {"date": "YYYY-MM-DD", "overwrite": bool}; else ValueError."""
    if not isinstance(event, dict):
        raise ValueError('event must be a JSON object like {"date": "YYYY-MM-DD"}')
    overwrite = event.get("overwrite", False)
    # Strict bool: a string such as "false" must not turn overwriting on.
    if not isinstance(overwrite, bool):
        raise ValueError("overwrite must be true or false")
    return parse_date(event.get("date")), overwrite


def get_token(secrets, secret_id: str) -> str:
    return secrets.get_secret_value(SecretId=secret_id)["SecretString"].strip()


def fetch_estimate(date: str, token: str, *, url: str, attempts: int = MAX_ATTEMPTS) -> bytes:
    """GET the raw API response body for the date.

    The API randomly answers 503, so server errors, timeouts and network errors are retried
    with exponential backoff (1 s, 2 s, 4 s). Client errors (4xx) and redirects (3xx, never
    followed) are not retried. Bodies are size-capped. Log lines and errors only carry the date,
    attempt, status and a redacted, truncated API message, never the request or token.
    """
    request = urllib.request.Request(
        f"{url}?{urllib.parse.urlencode({'date': date})}",
        headers={"Authorization": f"Bearer {token}"},
    )
    for attempt in range(1, attempts + 1):
        try:
            with _open(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
                body = response.read(MAX_BODY_BYTES + 1)
            if len(body) > MAX_BODY_BYTES:
                raise TouristApiError(f"Tourist API response is larger than {MAX_BODY_BYTES} bytes")
            return body
        except urllib.error.HTTPError as err:
            message = _error_text(err.read(MAX_ERROR_CHARS * 4), token)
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

    logger.info("%s: fetching tourist estimate", date)
    body = fetch_estimate(date, get_token(secrets, secret_id), url=url)
    validate(body, date)
    s3.put_object(Bucket=bucket, Key=key, Body=body, ContentType="application/json")
    logger.info("%s: written to %s", date, key)
    return {"date": date, "key": key, "status": "written"}


def handler(event, context):
    date, overwrite = parse_event(event)
    return ingest_date(
        boto3.client("s3"),
        boto3.client("secretsmanager"),
        date=date,
        bucket=os.environ["TARGET_BUCKET"],
        bronze_prefix=os.environ["BRONZE_PREFIX"],
        url=require_https(os.environ["TOURIST_API_URL"]),
        secret_id=os.environ["TOURIST_SECRET_NAME"],
        overwrite=overwrite,
    )
