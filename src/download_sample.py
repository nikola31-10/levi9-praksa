"""Download a small sample of Lviv pollution and weather files from S3,
then query the Tourist estimation API for the date of the downloaded files.

Bucket layout (both datasets share it):

    s3://levi9-praksa-2026-data/<dataset>/<location>/<DD-MM-YYYY>/<firehose-file>

Each file is a tiny CSV (header + one row) without a file extension.
Files are saved to data/raw/<dataset>/<DD-MM-YYYY>/<firehose-file>.csv

Usage:
    python src/download_sample.py                     # 5 files per dataset
    python src/download_sample.py -n 10               # 10 files per dataset
    python src/download_sample.py --date 2022-04-01   # override tourist API date
"""

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

import boto3

BUCKET = "levi9-praksa-2026-data"
LOCATION = "1979 - Zelena 27, Lviv, Ukraine"
DATASETS = ("pollution", "weather")
DEFAULT_OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "raw"

TOURIST_API_URL = "https://c4frojrhvq24ycydp5s2xxiytq0qjzop.lambda-url.eu-north-1.on.aws/"
TOURIST_SECRET_NAME = "tourist_estimate_token"
TOURIST_SECRET_REGION = "eu-north-1"

# Firehose file names embed the timestamp: ...-firehose-2-2022-04-01-00-20-43-<uuid>
TIMESTAMP_RE = re.compile(r"(\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2})-[0-9a-f-]+$")


def list_keys(s3, prefix: str) -> list[str]:
    """Return all object keys under the prefix, sorted chronologically."""
    paginator = s3.get_paginator("list_objects_v2")
    keys = [
        obj["Key"]
        for page in paginator.paginate(Bucket=BUCKET, Prefix=prefix)
        for obj in page.get("Contents", [])
    ]

    def sort_key(key: str) -> str:
        match = TIMESTAMP_RE.search(key)
        return match.group(1) if match else key

    return sorted(keys, key=sort_key)


def download_sample(s3, dataset: str, n: int, out_dir: Path) -> list[Path]:
    # Trailing slash matters: without it the prefix would also match
    # e.g. "pollution-reduced/" or other locations starting with the same text.
    prefix = f"{dataset}/{LOCATION}/"
    keys = list_keys(s3, prefix)
    print(f"[{dataset}] {len(keys)} files found under s3://{BUCKET}/{prefix}")

    saved = []
    for key in keys[:n]:
        relative = key[len(prefix) :]  # "<DD-MM-YYYY>/<firehose-file>"
        target = out_dir / dataset / f"{relative}.csv"
        target.parent.mkdir(parents=True, exist_ok=True)
        s3.download_file(BUCKET, key, str(target))
        saved.append(target)
        print(f"  -> {target.relative_to(out_dir.parent.parent)}")
    return saved


def get_tourist_token() -> str:
    """Fetch the Tourist API bearer token from AWS Secrets Manager."""
    sm = boto3.client("secretsmanager", region_name=TOURIST_SECRET_REGION)
    return sm.get_secret_value(SecretId=TOURIST_SECRET_NAME)["SecretString"].strip()


def fetch_tourist_estimate(date: str, token: str, retries: int = 5) -> dict:
    """GET the tourist estimate for a date in YYYY-MM-DD format.

    The API intermittently answers 503 "Service temporarily unavailable",
    so 5xx responses are retried with exponential backoff.
    """
    url = f"{TOURIST_API_URL}?{urllib.parse.urlencode({'date': date})}"
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as err:
            body = err.read().decode(errors="replace")
            if err.code < 500 or attempt == retries:
                raise SystemExit(f"Tourist API error {err.code}: {body}") from err
            delay = 2 ** (attempt - 1)
            print(f"Tourist API returned {err.code}, retrying in {delay}s ({attempt}/{retries})")
            time.sleep(delay)
    raise AssertionError("unreachable")


def print_tourist_estimate(data: dict) -> None:
    print(f"\nTourist estimate for {data.get('for_date')}:")
    info = data.get("info", [])
    if not info:
        print("  (no entries)")
    width = max((len(str(item.get("name", ""))) for item in info), default=0)
    for item in info:
        print(f"  {str(item.get('name')):<{width}}  {item.get('estimated_no_people')}")


def folder_to_iso_date(path: Path) -> str:
    """Convert a 'DD-MM-YYYY' date folder name to 'YYYY-MM-DD'."""
    return datetime.strptime(path.parent.name, "%d-%m-%Y").strftime("%Y-%m-%d")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-n", type=int, default=5, help="files per dataset (default: 5)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_DIR, help="output directory")
    parser.add_argument(
        "--date",
        help="tourist API date, YYYY-MM-DD (default: date of the first downloaded file)",
    )
    args = parser.parse_args()
    # City names like "Iași" break the default Windows console encoding.
    sys.stdout.reconfigure(encoding="utf-8")

    s3 = boto3.client("s3")
    saved = [path for ds in DATASETS for path in download_sample(s3, ds, args.n, args.out)]
    print(f"Done: {len(saved)} files saved to {args.out}")

    date = args.date or (folder_to_iso_date(saved[0]) if saved else None)
    if date is None:
        raise SystemExit("No files downloaded and no --date given; skipping Tourist API call.")
    print_tourist_estimate(fetch_tourist_estimate(date, get_tourist_token()))


if __name__ == "__main__":
    main()
