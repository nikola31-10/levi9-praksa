"""Run the DP-11 analysis queries in Athena and save their results as CSV.

Every ``analysis/NN_*.sql`` file is run against ``dp_nikola.city_daily`` in the order of its
number. Athena writes the query results to ``s3://<data lake bucket>/athena-results/``: the bucket
is read from the ``NikolaDataLakeStack`` output ``DataLakeBucketName`` at runtime and passed per
query, so the shared ``primary`` workgroup is never changed and nothing account-specific ends up
in the repository.

``--verify`` also loads the whole table and recomputes Q1–Q3 in pandas with its own weekday and
week logic; every Athena number must match (floats within 1e-9, ``docs/data-profile.md`` §8).

Usage (AWS access through ``AWS_PROFILE``):
    python analysis/run_queries.py [--verify] [--rows 10]
"""

import argparse
import sys
from pathlib import Path

import awswrangler as wr
import boto3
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
    """Recompute Q1–Q3 from the whole table in pandas, independently of the SQL."""
    df = table.copy()
    df["date"] = pd.to_datetime(df["date"])

    top = df.sort_values(["tourists", "date"], ascending=[False, True]).head(10)
    q1 = pd.DataFrame(
        {
            "date": top["date"].dt.date.astype(str),
            "weekday": top["date"].dt.day_name(),
            "tourists": top["tourists"],
            "pm25_avg": top["pm25_avg"],
            "pm10_avg": top["pm10_avg"],
            "period_days": len(df),
            "period_avg_tourists": df["tourists"].mean(),
        }
    )

    df["day_type"] = df["date"].dt.day_of_week.map(lambda d: "weekend" if d >= 5 else "weekday")
    q2 = (
        df.groupby("day_type")
        .agg(
            days=("date", "size"),
            avg_pm25=("pm25_avg", "mean"),
            avg_pm10=("pm10_avg", "mean"),
            days_above_who=("pm25_above_who", "sum"),
            avg_tourists=("tourists", "mean"),
            avg_temperature=("temperature_avg", "mean"),
        )
        .reset_index()
    )

    df["week_start"] = (df["date"] - pd.to_timedelta(df["date"].dt.day_of_week, unit="D")).dt.date
    q3 = (
        df.groupby("week_start")
        .agg(
            days=("date", "size"),
            avg_tourists=("tourists", "mean"),
            total_tourists=("tourists", "sum"),
            avg_pm25=("pm25_avg", "mean"),
            avg_temperature=("temperature_avg", "mean"),
            avg_humidity=("humidity_avg", "mean"),
            avg_wind_speed=("wind_speed_avg", "mean"),
        )
        .reset_index()
    )
    q3["week_start"] = q3["week_start"].astype(str)

    daily = df.sort_values("date")
    q4 = pd.DataFrame(
        {
            "date": daily["date"].dt.date.astype(str),
            "day_type": daily["day_type"],
            "tourists": daily["tourists"],
            "pm25_avg": daily["pm25_avg"],
            "temperature_avg": daily["temperature_avg"],
            "is_complete_day": daily["is_complete_day"],
        }
    )
    return {
        "01_top_visitor_days": q1,
        "02_weekend_vs_weekday": q2,
        "03_weekly_trend": q3,
        "04_daily_series": q4,
    }


def differences(name: str, athena: pd.DataFrame, expected: pd.DataFrame) -> list[str]:
    """Compare every column of ``expected`` with the same Athena column, row by row."""
    if len(athena) != len(expected):
        return [f"{name}: {len(athena)} rows in Athena, {len(expected)} recomputed"]
    found = []
    actual = athena.reset_index(drop=True)
    for column in expected.columns:
        mine = expected[column].reset_index(drop=True)
        theirs = actual[column]
        if pd.api.types.is_float_dtype(mine) or pd.api.types.is_float_dtype(theirs):
            bad = (mine.astype(float) - theirs.astype(float)).abs() > TOLERANCE
        else:
            bad = mine.astype(str) != theirs.astype(str)
        found += [
            f"{name}.{column}[{i}]: athena={theirs[i]!r} pandas={mine[i]!r}" for i in bad[bad].index
        ]
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--verify", action="store_true", help="recompute Q1–Q3 in pandas and compare"
    )
    parser.add_argument("--rows", type=int, default=10, help="sample rows printed per query")
    args = parser.parse_args()

    session = boto3.Session(region_name=REGION)
    s3_output = f"s3://{data_lake_bucket(session)}/{RESULTS_PREFIX}"
    RESULTS_DIR.mkdir(exist_ok=True)
    pd.set_option("display.width", 200)
    pd.set_option("display.max_columns", 30)

    results = {}
    for sql_file in sorted(ANALYSIS_DIR.glob("[0-9][0-9]_*.sql")):
        result = run_query(sql_file.read_text(encoding="utf-8"), s3_output, session)
        result.to_csv(RESULTS_DIR / f"{sql_file.stem}.csv", index=False)
        results[sql_file.stem] = result
        print(f"\n=== {sql_file.name}: {len(result)} rows (first {args.rows}) ===")
        print(result.head(args.rows).to_string(index=False))

    if not args.verify:
        return 0
    table = run_query(f"SELECT * FROM {TABLE}", s3_output, session)
    problems = []
    for name, expected in expected_results(table).items():
        problems += differences(name, results[name], expected)
    print(f"\n=== verify: {len(table)} rows recomputed in pandas ===")
    ok = "OK: every Athena number matches the pandas recomputation"
    print("\n".join(problems) if problems else ok)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
