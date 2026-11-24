"""Backfill bronze/tourist/: invoke the bronze tourist Lambda for every pollution date.

Dates are the unique day folders under bronze/pollution/<location>/ in the data lake bucket
(DD-MM-YYYY), converted to the API's YYYY-MM-DD and processed in chronological order. The bucket
and the function name come from the outputs of the CDK stack.

Dry run by default (only lists the dates). With --run each date is invoked synchronously, one at a
time; a failed date is reported and the rest continue. The Lambda skips dates that already exist in
bronze, so the backfill can be re-run safely.

Usage:
    python src/backfill_tourist.py           # dry run: list dates
    python src/backfill_tourist.py --run     # invoke the Lambda for every date
"""

import argparse
import json
import sys
from collections import Counter
from datetime import datetime

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

STACK_NAME = "NikolaDataLakeStack"
LOCATION = "1979 - Zelena 27, Lviv, Ukraine"
REGION = "eu-north-1"
BRONZE_PREFIX = "bronze"

# The Lambda may run up to its 90 s timeout; botocore's default read timeout is 60 s. No client
# retries: a retried read timeout would start a second, overlapping invocation.
LAMBDA_CLIENT_CONFIG = Config(read_timeout=120, retries={"total_max_attempts": 1})


def stack_outputs(cfn, stack_name: str) -> dict[str, str]:
    [stack] = cfn.describe_stacks(StackName=stack_name)["Stacks"]
    return {o["OutputKey"]: o["OutputValue"] for o in stack.get("Outputs", [])}


def pollution_dates(
    s3, bucket: str, location: str, bronze_prefix: str = BRONZE_PREFIX
) -> list[str]:
    """Unique YYYY-MM-DD dates of the day folders under bronze/pollution/<location>/."""
    # Trailing slash: must not match other locations that start with the same text.
    prefix = f"{bronze_prefix}/pollution/{location}/"
    paginator = s3.get_paginator("list_objects_v2")
    folders = {
        common["Prefix"][len(prefix) :].rstrip("/")
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix, Delimiter="/")
        for common in page.get("CommonPrefixes", [])
    }
    # strptime raises ValueError for anything that is not a DD-MM-YYYY folder.
    return sorted(datetime.strptime(f, "%d-%m-%Y").date().isoformat() for f in folders)


def invoke_date(lambda_client, function_name: str, date: str) -> tuple[str, str]:
    """Invoke the Lambda for one date; return (status, detail). Never raises for one bad date."""
    try:
        response = lambda_client.invoke(
            FunctionName=function_name,
            InvocationType="RequestResponse",
            Payload=json.dumps({"date": date}),
        )
        payload = json.loads(response["Payload"].read() or b"null")
    except (BotoCoreError, ClientError, ValueError) as err:  # throttling, timeout, bad JSON
        return "failed", f"{type(err).__name__}: {err}"
    if response.get("FunctionError"):
        message = payload.get("errorMessage") if isinstance(payload, dict) else payload
        return "failed", f"{response['FunctionError']}: {message}"
    if not isinstance(payload, dict) or payload.get("status") not in ("written", "skipped"):
        return "failed", f"unexpected Lambda response: {payload!r}"
    return payload["status"], payload.get("key", "")


def run(argv, *, cfn, s3, lambda_client) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run", action="store_true", help="invoke the Lambda (default: dry run)")
    parser.add_argument("--stack", default=STACK_NAME, help=f"CDK stack (default: {STACK_NAME})")
    parser.add_argument("--location", default=LOCATION, help="location folder in bronze/pollution/")
    args = parser.parse_args(argv)

    outputs = stack_outputs(cfn, args.stack)
    missing = [k for k in ("DataLakeBucketName", "BronzeTouristFunctionName") if k not in outputs]
    if missing:
        raise SystemExit(f"Stack {args.stack} has no output(s): {', '.join(missing)}")
    bucket, function_name = outputs["DataLakeBucketName"], outputs["BronzeTouristFunctionName"]

    dates = pollution_dates(s3, bucket, args.location)
    if not dates:
        print(f"No pollution dates found under bronze/pollution/{args.location}/")
        return 1
    print(f"{len(dates)} dates: {dates[0]} .. {dates[-1]}")

    if not args.run:
        print("\n".join(dates))
        print(f"Dry run: {len(dates)} dates, Lambda not invoked (use --run).")
        return 0

    summary = Counter({"written": 0, "skipped": 0, "failed": 0})
    for date in dates:
        status, detail = invoke_date(lambda_client, function_name, date)
        summary[status] += 1
        print(f"  {date}  {status:<8} {detail}")
    print(" ".join(f"{k}={summary[k]}" for k in ("written", "skipped", "failed")))
    return 1 if summary["failed"] else 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    return run(
        sys.argv[1:],
        cfn=boto3.client("cloudformation", region_name=REGION),
        s3=boto3.client("s3", region_name=REGION),
        lambda_client=boto3.client("lambda", region_name=REGION, config=LAMBDA_CLIENT_CONFIG),
    )


if __name__ == "__main__":
    sys.exit(main())
