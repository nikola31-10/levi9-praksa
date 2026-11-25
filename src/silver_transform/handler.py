"""Build the silver pollution, weather and tourist tables from the bronze layer.

Bronze layout:  s3://<DATA_LAKE_BUCKET>/<BRONZE_PREFIX>/
                  <pollution|weather>/<CITY_LOCATION>/<DD-MM-YYYY>/<file>   (CSV)
                  tourist/<YYYY-MM-DD>.json                                 (all cities)
Silver layout:  s3://<DATA_LAKE_BUCKET>/<SILVER_PREFIX>/<dataset>/date=YYYY-MM-DD/<file>.parquet

Every run rebuilds each silver table from all of its bronze files (mode="overwrite"), so runs are
idempotent. wr.s3.to_parquet writes the Parquet files and registers/updates the Glue table
<GLUE_DATABASE>.<dataset> in the same call. All cleaning and data quality logic lives in the pure
`transforms`, `tourist` and `quality` modules; this module only does I/O and logging. The Lambda
event is ignored: everything comes from configuration.

Configuration comes from environment variables (set by the CDK stack):
    DATA_LAKE_BUCKET  data lake bucket (bronze input and silver output)
    CITY_LOCATION     location folder of the city, e.g. "1979 - Zelena 27, Lviv, Ukraine"
    DATASETS          comma-separated datasets, e.g. "pollution,weather,tourist"
    BRONZE_PREFIX     bronze layer prefix, e.g. "bronze"
    SILVER_PREFIX     silver layer prefix, e.g. "silver"
    GLUE_DATABASE     Glue database of the silver tables
"""

import io
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor

import awswrangler as wr
import boto3
import pandas as pd
from botocore.config import Config
from botocore.exceptions import ClientError

import tourist
import transforms

logger = logging.getLogger()
logger.setLevel(logging.INFO)

TOURIST_DATASET = "tourist"
# Every hour arrives in two Firehose files, so dropped duplicates are normal; any other reason
# means bad source data and is logged as a WARNING.
EXPECTED_DROP_REASONS = frozenset({"duplicate"})

# Thousands of tiny (~400 B) objects: reading them is latency-bound, so fetch in parallel.
READ_WORKERS = 16
# Real bronze files are ~0.3-0.4 KB; anything far larger is a bad delivery, not a measurement.
MAX_BRONZE_OBJECT_BYTES = 64 * 1024


def s3_client():
    """S3 client whose connection pool fits all reader threads (botocore's default is 10)."""
    return boto3.client("s3", config=Config(max_pool_connections=READ_WORKERS))


def list_keys(s3, bucket: str, prefix: str) -> list[str]:
    """Return all object keys under the prefix (paginated, a city has >1000 files)."""
    paginator = s3.get_paginator("list_objects_v2")
    return [
        obj["Key"]
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix)
        for obj in page.get("Contents", [])
    ]


def read_object(s3, bucket: str, key: str) -> bytes:
    """Return the body of a bronze object; ValueError if it is larger than the cap."""
    response = s3.get_object(Bucket=bucket, Key=key)
    # Checked before reading the body, so a bad delivery cannot exhaust memory.
    if response["ContentLength"] > MAX_BRONZE_OBJECT_BYTES:
        response["Body"].close()
        raise ValueError(
            f"Bronze object too large ({response['ContentLength']} bytes > "
            f"{MAX_BRONZE_OBJECT_BYTES}): {key!r}"
        )
    return response["Body"].read()


def read_raw(s3, bucket: str, keys: list[str]) -> pd.DataFrame:
    """Read bronze CSV files as text and add each file's delivery time (for deduplication).

    A file that cannot be read (too large, not CSV) fails the run before silver is touched: the
    Firehose CSV files are a fixed contract, so a broken one means the source changed.
    """

    def read_one(key: str) -> pd.DataFrame:
        body = read_object(s3, bucket, key)
        # Text only (dtype=str, no NA guessing): all typing happens in the tested transforms.
        frame = pd.read_csv(io.BytesIO(body), dtype=str, keep_default_na=False)
        frame[transforms.DELIVERED_AT] = transforms.parse_delivery_time(key)
        return frame

    with ThreadPoolExecutor(max_workers=READ_WORKERS) as pool:
        frames = list(pool.map(read_one, keys))
    return pd.concat(frames, ignore_index=True)


def read_tourist(s3, bucket: str, keys: list[str], prefix: str) -> tuple[pd.DataFrame, list[str]]:
    """Read bronze tourist JSON files; return their raw rows and the keys of rejected files.

    Only files directly under the prefix are read: a stray copy in a sub-folder would otherwise
    turn the real day into a conflicting duplicate. A file that is nested, cannot be fetched, is
    too large or is not a tourist response is skipped (logged with its key only, never its
    content) instead of failing the run: the other days are still good.
    """

    def reject(key: str, reason: str) -> None:
        logger.warning(json.dumps({"event": "silver_rejected_file", "key": key, "reason": reason}))

    def read_one(key: str) -> pd.DataFrame | None:
        if "/" in key[len(prefix) :]:
            reject(key, f"Tourist file is not directly under {prefix!r}")
            return None
        try:
            return tourist.parse_tourist_file(key, read_object(s3, bucket, key))
        except ValueError as error:
            # The message is ours (key, size or shape), never the file content.
            reject(key, str(error))
        except ClientError as error:
            # E.g. deleted since the listing, or encrypted with a key the role cannot use.
            reject(key, f"S3 error {error.response['Error'].get('Code', 'Unknown')}")
        return None

    with ThreadPoolExecutor(max_workers=READ_WORKERS) as pool:
        frames = dict(zip(keys, pool.map(read_one, keys), strict=True))
    rejected = [key for key, frame in frames.items() if frame is None]
    good = [frame for frame in frames.values() if frame is not None]
    raw = pd.concat(good, ignore_index=True) if good else pd.DataFrame(columns=tourist.RAW_COLUMNS)
    return raw, rejected


def transform_dataset(
    s3,
    *,
    bucket: str,
    location: str,
    dataset: str,
    bronze_prefix: str,
    silver_prefix: str,
    database: str,
) -> dict:
    """Rebuild silver/<dataset>/ and its Glue table from bronze; return the quality counts.

    Bad rows are dropped and counted; one JSON line per dataset reports them (WARNING if rows
    were dropped for any reason other than the expected duplicate deliveries). If no valid row
    is left, the run fails before writing, so the previous silver table stays in place.
    """
    # Tourist files hold all cities (bronze/tourist/YYYY-MM-DD.json); the sensor data is per
    # location. Trailing slash: otherwise the prefix also matches locations with the same start.
    if dataset == TOURIST_DATASET:
        prefix = f"{bronze_prefix}/{dataset}/"
    else:
        prefix = f"{bronze_prefix}/{dataset}/{location}/"
    keys = list_keys(s3, bucket, prefix)
    if not keys:
        # Overwriting silver with an empty table must never happen silently.
        raise ValueError(f"No bronze files for {dataset!r} under {prefix!r}")

    if dataset == TOURIST_DATASET:
        raw, rejected = read_tourist(s3, bucket, keys, prefix)
        silver, report = tourist.tourist_to_silver(raw)
    else:
        rejected = []
        silver, report = transforms.to_silver(read_raw(s3, bucket, keys), dataset)

    summary = {"files": len(keys), "files_rejected": len(rejected), **report.as_dict()}
    unexpected_drops = set(report.dropped) - EXPECTED_DROP_REASONS
    logger.log(
        logging.WARNING if unexpected_drops or rejected else logging.INFO,
        json.dumps({"event": "silver_quality", "dataset": dataset, **summary}),
    )
    if report.rows_out == 0:
        raise ValueError(f"No valid rows left for {dataset!r}; silver was not changed")

    wr.s3.to_parquet(
        df=silver,
        path=f"s3://{bucket}/{silver_prefix}/{dataset}/",
        dataset=True,
        mode="overwrite",
        partition_cols=[transforms.PARTITION_COLUMN],
        database=database,
        table=dataset,
        # Partition values are YYYY-MM-DD text in the folder names; register them as real dates.
        dtype={transforms.PARTITION_COLUMN: "date"},
    )

    return {**summary, "partitions": silver[transforms.PARTITION_COLUMN].nunique()}


def handler(event, context):
    datasets = [d.strip() for d in os.environ["DATASETS"].split(",") if d.strip()]
    s3 = s3_client()
    return {
        dataset: transform_dataset(
            s3,
            bucket=os.environ["DATA_LAKE_BUCKET"],
            location=os.environ["CITY_LOCATION"],
            dataset=dataset,
            bronze_prefix=os.environ["BRONZE_PREFIX"],
            silver_prefix=os.environ["SILVER_PREFIX"],
            database=os.environ["GLUE_DATABASE"],
        )
        for dataset in datasets
    }
