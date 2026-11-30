"""Run the DP-11 analysis queries in Athena and save their results as CSV.

Every ``analysis/NN_*.sql`` file is run against ``dp_nikola.city_daily`` in the order of its
number. Athena writes the query results to ``s3://<data lake bucket>/athena-results/``: the bucket
is read from the ``NikolaDataLakeStack`` output ``DataLakeBucketName`` at runtime and passed per
query, so the shared ``primary`` workgroup is never changed and nothing account-specific ends up
in the repository.

``--verify`` also loads the whole table and recomputes every column of every query in pandas with
its own weekday and week logic; every value must match (floats within 1e-9, a NULL on one side only
is a difference, ``docs/data-profile.md`` §8). With ``--verify`` the CSVs are written only if
everything matches.

Usage (AWS access through ``AWS_PROFILE``):
    python analysis/run_queries.py [--verify] [--rows 10]
"""

import argparse
import sys
from pathlib import Path

import awswrangler as wr
import boto3
import numpy as np
import pandas as pd

REGION = "eu-north-1"
STACK_NAME = "NikolaDataLakeStack"
BUCKET_OUTPUT_KEY = "DataLakeBucketName"
RESULTS_PREFIX = "athena-results/"
TABLE = "dp_nikola.city_daily"
TOLERANCE = 1e-9

ANALYSIS_DIR = Path(__file__).resolve().parent
RESULTS_DIR = ANALYSIS_DIR / "results"


def data_lake_bucket(session: boto3.Session) -> str:
    """Return the data lake bucket name from the stack outputs."""
    stack = session.client("cloudformation").describe_stacks(StackName=STACK_NAME)["Stacks"][0]
    for output in stack.get("Outputs", []):
        if output["OutputKey"] == BUCKET_OUTPUT_KEY:
            return output["OutputValue"]
    raise RuntimeError(f"stack {STACK_NAME} has no output {BUCKET_OUTPUT_KEY}")


def run_query(sql: str, s3_output: str, session: boto3.Session) -> pd.DataFrame:
    """Run one query in Athena (no CTAS, so no temporary tables in the database)."""
    return wr.athena.read_sql_query(
        sql,
        database="dp_nikola",
        ctas_approach=False,
        s3_output=s3_output,
        boto3_session=session,
    )


def expected_results(table: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Recompute every column of every query from the whole table, independently of the SQL."""
    df = table.copy()
    df["date"] = pd.to_datetime(df["date"])
    df["day_type"] = df["date"].dt.day_of_week.map(lambda d: "weekend" if d >= 5 else "weekday")
    df["week_start"] = (df["date"] - pd.to_timedelta(df["date"].dt.day_of_week, unit="D")).dt.date
    df["incomplete"] = ~df["is_complete_day"].astype(bool)

    q0 = pd.DataFrame(
        {
            "days": [len(df)],
            "distinct_dates": df["date"].nunique(),
            "first_date": str(df["date"].min().date()),
            "last_date": str(df["date"].max().date()),
            "incomplete_days": df["incomplete"].sum(),
            "null_pm25": df["pm25_avg"].isna().sum(),
            "null_pm10": df["pm10_avg"].isna().sum(),
            "null_tourists": df["tourists"].isna().sum(),
            "null_temperature": df["temperature_avg"].isna().sum(),
            "distinct_pm25_values": df["pm25_avg"].round(9).nunique(),
            "distinct_pm10_values": df["pm10_avg"].round(9).nunique(),
            "pm25_spread": df["pm25_avg"].max() - df["pm25_avg"].min(),
            "pm10_spread": df["pm10_avg"].max() - df["pm10_avg"].min(),
            "days_above_who": df["pm25_above_who"].astype(bool).sum(),
        }
    )

    top = df.sort_values(["tourists", "date"], ascending=[False, True]).head(10)
    q1 = top[
        [
            "tourists",
            "pm25_avg",
            "pm10_avg",
            "pm25_above_who",
            "temperature_avg",
            "humidity_avg",
            "wind_speed_avg",
            "hours_measured",
            "is_complete_day",
        ]
    ].copy()
    q1.insert(0, "weekday", top["date"].dt.day_name())
    q1.insert(0, "date", top["date"].dt.date.astype(str))
    q1.insert(0, "visitor_rank", top["tourists"].rank(method="min", ascending=False).astype(int))
    q1["period_days"] = len(df)
    q1["period_avg_tourists"] = df["tourists"].mean()
    q1["period_avg_pm25"] = df["pm25_avg"].mean()
    q1["period_avg_pm10"] = df["pm10_avg"].mean()

    q2 = (
        df.groupby("day_type")
        .agg(
            days=("date", "size"),
            incomplete_days=("incomplete", "sum"),
            avg_pm25=("pm25_avg", "mean"),
            min_pm25=("pm25_avg", "min"),
            max_pm25=("pm25_avg", "max"),
            avg_pm10=("pm10_avg", "mean"),
            min_pm10=("pm10_avg", "min"),
            max_pm10=("pm10_avg", "max"),
            days_above_who=("pm25_above_who", "sum"),
            avg_tourists=("tourists", "mean"),
            avg_temperature=("temperature_avg", "mean"),
        )
        .reset_index()
    )

    q3 = (
        df.groupby("week_start")
        .agg(
            days=("date", "size"),
            first_date=("date", "min"),
            last_date=("date", "max"),
            avg_tourists=("tourists", "mean"),
            total_tourists=("tourists", "sum"),
            avg_pm25=("pm25_avg", "mean"),
            avg_pm10=("pm10_avg", "mean"),
            avg_temperature=("temperature_avg", "mean"),
            avg_humidity=("humidity_avg", "mean"),
            avg_wind_speed=("wind_speed_avg", "mean"),
        )
        .reset_index()
    )
    for column in ("week_start", "first_date", "last_date"):
        q3[column] = pd.to_datetime(q3[column]).dt.date.astype(str)

    daily = df.sort_values("date")
    q4 = daily[
        [
            "day_type",
            "tourists",
            "pm25_avg",
            "pm10_avg",
            "temperature_avg",
            "hours_measured",
            "is_complete_day",
        ]
    ].copy()
    q4.insert(0, "date", daily["date"].dt.date.astype(str))
    return {
        "00_data_check": q0,
        "01_top_visitor_days": q1,
        "02_weekend_vs_weekday": q2,
        "03_weekly_trend": q3,
        "04_daily_series": q4,
    }


def differences(name: str, athena: pd.DataFrame, expected: pd.DataFrame) -> list[str]:
    """Compare two results: same columns, same row count, then every value row by row.

    Floats must match within ``TOLERANCE``; a NULL/NaN on one side only is a difference.
    """
    missing = sorted(set(expected.columns) - set(athena.columns))
    extra = sorted(set(athena.columns) - set(expected.columns))
    if missing or extra:
        return [f"{name}: columns missing in Athena {missing}, not recomputed {extra}"]
    if len(athena) != len(expected):
        return [f"{name}: {len(athena)} rows in Athena, {len(expected)} recomputed"]
    found = []
    actual = athena.reset_index(drop=True)
    for column in expected.columns:
        mine = expected[column].reset_index(drop=True)
        theirs = actual[column]
        if pd.api.types.is_float_dtype(mine) or pd.api.types.is_float_dtype(theirs):
            same = np.isclose(
                mine.astype(float), theirs.astype(float), rtol=0, atol=TOLERANCE, equal_nan=True
            )
            bad = pd.Series(~same)
        else:
            bad = mine.astype(str) != theirs.astype(str)
        found += [
            f"{name}.{column}[{i}]: athena={theirs[i]!r} pandas={mine[i]!r}" for i in bad[bad].index
        ]
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--verify",
        action="store_true",
        help="recompute every query in pandas; save the CSVs only if everything matches",
    )
    parser.add_argument("--rows", type=int, default=10, help="sample rows printed per query")
    args = parser.parse_args()

    session = boto3.Session(region_name=REGION)
    s3_output = f"s3://{data_lake_bucket(session)}/{RESULTS_PREFIX}"
    pd.set_option("display.width", 200)
    pd.set_option("display.max_columns", 30)

    results = {}
    for sql_file in sorted(ANALYSIS_DIR.glob("[0-9][0-9]_*.sql")):
        result = run_query(sql_file.read_text(encoding="utf-8"), s3_output, session)
        results[sql_file.stem] = result
        print(f"\n=== {sql_file.name}: {len(result)} rows (first {args.rows}) ===")
        print(result.head(args.rows).to_string(index=False))

    if args.verify:
        table = run_query(f"SELECT * FROM {TABLE}", s3_output, session)
        expected = expected_results(table)
        problems = [f"no pandas recomputation for {name}" for name in results.keys() - expected]
        for name, frame in expected.items():
            problems += differences(name, results[name], frame)
        print(f"\n=== verify: {len(results)} queries recomputed from {len(table)} rows ===")
        if problems:
            print("\n".join(problems))
            print("Results NOT saved: fix the differences first.")
            return 1
        print("OK: every column of every query matches the pandas recomputation")

    RESULTS_DIR.mkdir(exist_ok=True)
    for name, result in results.items():
        result.to_csv(RESULTS_DIR / f"{name}.csv", index=False)
    print(f"Saved {len(results)} result files to {RESULTS_DIR.relative_to(ANALYSIS_DIR.parent)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
