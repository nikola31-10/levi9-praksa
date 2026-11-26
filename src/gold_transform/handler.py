"""Build the gold table city_daily (one row = one city, one local day) from the silver tables.

Silver input:  s3://<DATA_LAKE_BUCKET>/<SILVER_PREFIX>/{pollution,weather,tourist}/date=YYYY-MM-DD/
Gold output:   s3://<DATA_LAKE_BUCKET>/<GOLD_PREFIX>/<GOLD_TABLE>/<file>.parquet   (no partitions)

Silver is read straight from S3 (no Glue/Athena call). Every run rebuilds the whole gold table
(mode="overwrite"), so runs are idempotent; wr.s3.to_parquet also registers the Glue table
<GLUE_DATABASE>.<GOLD_TABLE> with the column names, order and types of city_daily.GOLD_SCHEMA (the
contract shared by all cities). All metric logic lives in the pure `city_daily` module; this
module only does I/O, checks the inputs and logs. The Lambda event is ignored.

Configuration comes from environment variables (set by the CDK stack):
    DATA_LAKE_BUCKET  data lake bucket (silver input and gold output)
    SILVER_PREFIX     silver layer prefix, e.g. "silver"
    GOLD_PREFIX       gold layer prefix, e.g. "gold"
    GLUE_DATABASE     Glue database of the gold table, e.g. "dp_nikola"
    GOLD_TABLE        gold table name, e.g. "city_daily"
    CITY_LOCATION     the station's silver `location`, e.g. "1979 - Zelena 27, Lviv, Ukraine"
    CITY, COUNTRY     e.g. "Lviv", "Ukraine" (city as in the Tourist API)
    STATION_ID        e.g. "1979"
    DATE_FROM/DATE_TO first and last local date of the table, YYYY-MM-DD (inclusive)
"""

import json
import logging
import os
import re
from datetime import date

import awswrangler as wr
import pandas as pd

import city_daily

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Only the columns the metrics need; `date` (the partition) is added by dataset=True.
SILVER_COLUMNS = {
    "pollution": ["location", "time_nano", "pm2_5", "pm10"],
    "weather": ["location", "time_nano", "temperature", "humidity", "wind_speed_kmh"],
    "tourist": ["city", "estimated_no_people"],
}
# Tables measured at our station: every row must belong to CITY_LOCATION.
STATION_TABLES = ("pollution", "weather")
WEATHER_AVERAGES = ["temperature_avg", "humidity_avg", "wind_speed_avg"]


def read_silver(bucket: str, silver_prefix: str, dataset: str) -> pd.DataFrame:
    """Read a whole silver table; `date` comes back as a datetime.date (it is the partition)."""
    path = f"s3://{bucket}/{silver_prefix}/{dataset}/"
    try:
        frame = wr.s3.read_parquet(path, dataset=True, columns=SILVER_COLUMNS[dataset])
    except wr.exceptions.NoFilesFound as error:
        raise ValueError(f"No silver {dataset!r} files under {path!r}") from error
    # Partition values are YYYY-MM-DD text in the folder names.
    frame[city_daily.DATE] = pd.to_datetime(
        frame[city_daily.DATE].astype(str), format="%Y-%m-%d"
    ).dt.date
    return frame


def check_station(frame: pd.DataFrame, dataset: str, location: str) -> None:
    """Raise if a silver station table holds rows of another location (they would be averaged)."""
    foreign = frame["location"] != location
    if foreign.any():
        # Only a count: the location text comes from the data, not from us.
        raise ValueError(
            f"Silver {dataset!r} has {int(foreign.sum())} row(s) of another location than "
            f"CITY_LOCATION; gold was not changed"
        )


def check_rows_in_range(frame: pd.DataFrame, dataset: str, date_from: date, date_to: date) -> None:
    """Raise if a station table has no row in the date range (the gold table would be empty)."""
    dates = frame[city_daily.DATE]
    if not ((dates >= date_from) & (dates <= date_to)).any():
        raise ValueError(
            f"Silver {dataset!r} has no rows from {date_from} to {date_to}; gold was not changed"
        )


def summarize(table: pd.DataFrame, table_name: str) -> dict:
    """Counts only (never row values), for the log line and the Lambda result."""
    return {
        "table": table_name,
        "rows": len(table),
        "dates": int(table[city_daily.DATE].nunique()),
        "complete_days": int(table["is_complete_day"].sum()),
        "days_without_pollution": int((table["hours_measured"] == 0).sum()),
        "days_without_weather": int(table[WEATHER_AVERAGES].isna().all(axis=1).sum()),
        "days_without_tourists": int(table["tourists"].isna().sum()),
    }


def build_gold(
    *,
    bucket: str,
    silver_prefix: str,
    gold_prefix: str,
    database: str,
    table: str,
    location: str,
    city: str,
    country: str,
    station_id: int,
    date_from: date,
    date_to: date,
) -> dict:
    """Rebuild gold/<table>/ and its Glue table from silver; return the summary counts.

    Every input check runs before anything is written, so a failed run leaves the previous gold
    table in place.
    """
    silver = {dataset: read_silver(bucket, silver_prefix, dataset) for dataset in SILVER_COLUMNS}
    for dataset in STATION_TABLES:
        check_station(silver[dataset], dataset, location)
        check_rows_in_range(silver[dataset], dataset, date_from, date_to)
    # A single day without tourists stays a row with NULL tourists, but none in the whole range
    # means a broken tourist source: refuse to blank those columns of the whole table.
    check_rows_in_range(
        city_daily.daily_tourists(silver["tourist"], city), "tourist", date_from, date_to
    )

    gold = city_daily.build_city_daily(
        silver["pollution"],
        silver["weather"],
        silver["tourist"],
        city=city,
        country=country,
        station_id=station_id,
        date_from=date_from,
        date_to=date_to,
    )

    summary = summarize(gold, table)
    missing_data = any(summary[key] for key in summary if key.startswith("days_without_"))
    logger.log(
        logging.WARNING if missing_data else logging.INFO,
        json.dumps({"event": "gold_summary", **summary}),
    )

    wr.s3.to_parquet(
        df=gold,
        path=f"s3://{bucket}/{gold_prefix}/{table}/",
        dataset=True,
        mode="overwrite",
        database=database,
        table=table,
        # The contract: Glue gets exactly these names, order and types.
        dtype=city_daily.GOLD_SCHEMA,
    )
    return summary


_POSITIVE_INTEGER = re.compile(r"[1-9][0-9]{0,17}")


def station_id_from_env() -> int:
    """STATION_ID as a positive integer (it becomes the bigint station_id column)."""
    value = os.environ.get("STATION_ID", "")
    if not _POSITIVE_INTEGER.fullmatch(value):
        raise ValueError(f"STATION_ID must be a positive integer, got {value!r}")
    return int(value)


def handler(event, context):
    return build_gold(
        bucket=os.environ["DATA_LAKE_BUCKET"],
        silver_prefix=os.environ["SILVER_PREFIX"],
        gold_prefix=os.environ["GOLD_PREFIX"],
        database=os.environ["GLUE_DATABASE"],
        table=os.environ["GOLD_TABLE"],
        location=os.environ["CITY_LOCATION"],
        city=os.environ["CITY"],
        country=os.environ["COUNTRY"],
        station_id=station_id_from_env(),
        date_from=date.fromisoformat(os.environ["DATE_FROM"]),
        date_to=date.fromisoformat(os.environ["DATE_TO"]),
    )
