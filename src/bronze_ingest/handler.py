"""Copy raw city files from the source bucket into the bronze layer of the data lake.

Source layout:  s3://<SOURCE_BUCKET>/<folder>/<CITY_LOCATION>/<DD-MM-YYYY>/<firehose-file>
Bronze layout:  s3://<TARGET_BUCKET>/<BRONZE_PREFIX>/<folder>/<CITY_LOCATION>/<DD-MM-YYYY>/<firehose-file>

Objects are copied server-side, so their content is never changed. Files that already exist in
bronze are skipped, which makes repeated runs safe.

Configuration comes from environment variables (set by the CDK stack):
    SOURCE_BUCKET   bucket with the raw data (read-only)
    TARGET_BUCKET   data lake bucket
    CITY_LOCATION   location folder of the city, e.g. "1979 - Zelena 27, Lviv, Ukraine"
    SOURCE_FOLDERS  comma-separated dataset folders, e.g. "pollution,weather"
    BRONZE_PREFIX   bronze layer prefix, e.g. "bronze"
"""

import logging
import os

import boto3

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def list_keys(s3, bucket: str, prefix: str) -> list[str]:
    """Return all object keys under the prefix (paginated, a city has >1000 files)."""
    paginator = s3.get_paginator("list_objects_v2")
    return [
        obj["Key"]
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix)
        for obj in page.get("Contents", [])
    ]


def copy_to_bronze(
    s3,
    *,
    source_bucket: str,
    target_bucket: str,
    location: str,
    folders: list[str],
    bronze_prefix: str,
) -> dict[str, dict[str, int]]:
    """Copy new files of each folder into bronze; return copied/skipped counts per folder."""
    summary = {}
    for folder in folders:
        # Trailing slash matters: without it the prefix would also match other locations
        # that start with the same text (or folders like "pollution-reduced/").
        source_prefix = f"{folder}/{location}/"
        existing = set(list_keys(s3, target_bucket, f"{bronze_prefix}/{source_prefix}"))
        copied = skipped = 0
        for key in list_keys(s3, source_bucket, source_prefix):
            target_key = f"{bronze_prefix}/{key}"
            if target_key in existing:
                skipped += 1
                continue
            s3.copy_object(
                CopySource={"Bucket": source_bucket, "Key": key},
                Bucket=target_bucket,
                Key=target_key,
            )
            copied += 1
        summary[folder] = {"copied": copied, "skipped": skipped}
        logger.info("%s: copied=%d skipped=%d", folder, copied, skipped)
    return summary


def handler(event, context):
    folders = [f.strip() for f in os.environ["SOURCE_FOLDERS"].split(",") if f.strip()]
    return copy_to_bronze(
        boto3.client("s3"),
        source_bucket=os.environ["SOURCE_BUCKET"],
        target_bucket=os.environ["TARGET_BUCKET"],
        location=os.environ["CITY_LOCATION"],
        folders=folders,
        bronze_prefix=os.environ["BRONZE_PREFIX"],
    )
