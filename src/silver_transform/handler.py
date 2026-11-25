"""Build the silver pollution and weather tables from the bronze layer.

Bronze layout:  s3://<DATA_LAKE_BUCKET>/<BRONZE_PREFIX>/
                  <dataset>/<CITY_LOCATION>/<DD-MM-YYYY>/<file>
Silver layout:  s3://<DATA_LAKE_BUCKET>/<SILVER_PREFIX>/<dataset>/date=YYYY-MM-DD/<file>.parquet

Every run rebuilds each silver table from all of its bronze files (mode="overwrite"), so runs are
idempotent. wr.s3.to_parquet writes the Parquet files and registers/updates the Glue table
<GLUE_DATABASE>.<dataset> in the same call. All cleaning logic lives in the pure `transforms`
module; this module only does I/O. The Lambda event is ignored: everything comes from configuration.

Configuration comes from environment variables (set by the CDK stack):
    DATA_LAKE_BUCKET  data lake bucket (bronze input and silver output)
    CITY_LOCATION     location folder of the city, e.g. "1979 - Zelena 27, Lviv, Ukraine"
    DATASETS          comma-separated datasets, e.g. "pollution,weather"
    BRONZE_PREFIX     bronze layer prefix, e.g. "bronze"
    SILVER_PREFIX     silver layer prefix, e.g. "silver"
    GLUE_DATABASE     Glue database of the silver tables
"""

import io
import logging
import os
from concurrent.futures import ThreadPoolExecutor

import awswrangler as wr
import boto3
import pandas as pd
from botocore.config import Config

import transforms

logger = logging.getLogger()
logger.setLevel(logging.INFO)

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


def read_raw(s3, bucket: str, keys: list[str]) -> pd.DataFrame:
    """Read bronze CSV files as text and add each file's delivery time (for deduplication)."""

    def read_one(key: str) -> pd.DataFrame:
        response = s3.get_object(Bucket=bucket, Key=key)
        # Checked before reading the body, so a bad delivery cannot exhaust memory (and fails
        # the run before silver is touched).
        if response["ContentLength"] > MAX_BRONZE_OBJECT_BYTES:
            response["Body"].close()
            raise ValueError(
                f"Bronze object too large ({response['ContentLength']} bytes > "
                f"{MAX_BRONZE_OBJECT_BYTES}): {key!r}"
            )
        body = response["Body"].read()
        # Text only (dtype=str, no NA guessing): all typing happens in the tested transforms.
        frame = pd.read_csv(io.BytesIO(body), dtype=str, keep_default_na=False)
        frame[transforms.DELIVERED_AT] = transforms.parse_delivery_time(key)
        return frame

    with ThreadPoolExecutor(max_workers=READ_WORKERS) as pool:
        frames = list(pool.map(read_one, keys))
    return pd.concat(frames, ignore_index=True)


def transform_dataset(
    s3,
    *,
    bucket: str,
    location: str,
    dataset: str,
    bronze_prefix: str,
    silver_prefix: str,
    database: str,
) -> dict[str, int]:
    """Rebuild silver/<dataset>/ and its Glue table from bronze; return the counts."""
    # Trailing slash: without it the prefix would also match locations starting with the same text.
    keys = list_keys(s3, bucket, f"{bronze_prefix}/{dataset}/{location}/")
    if not keys:
        # Overwriting silver with an empty table must never happen silently.
        raise ValueError(f"No bronze files for {dataset!r} at {location!r}")

    silver, _report = transforms.to_silver(read_raw(s3, bucket, keys), dataset)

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

    summary = {
        "files": len(keys),
        "rows": len(silver),
        "partitions": silver[transforms.PARTITION_COLUMN].nunique(),
    }
    logger.info("%s: %s", dataset, summary)
    return summary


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
