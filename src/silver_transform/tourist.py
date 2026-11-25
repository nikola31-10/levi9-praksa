"""Pure transformation of bronze Tourist API responses into the silver tourist table.

Bronze: bronze/tourist/YYYY-MM-DD.json, the unchanged API response for that date:
    {"for_date": "YYYY-MM-DD", "info": [{"name": str, "estimated_no_people": int}, ...]}
Silver: one row per city and day: city, estimated_no_people (int64), date (YYYY-MM-DD).

All cities are kept (gold picks Lviv). Rows are checked for empty values, wrong types, values that
make no sense and duplicates; bad rows are dropped and counted per reason in a QualityReport. A
file that is not a tourist response at all raises ValueError, so the caller can skip and count it.
Nothing here touches AWS and no input is mutated.
"""

import json
import re
from datetime import date

import pandas as pd

from quality import INT64_LIMIT, QualityReport, drop_invalid, empty_values, out_of_range

# The file name is the date the API was asked for (DP-5): .../YYYY-MM-DD.json
_FILE_DATE = re.compile(r"(?:^|/)(\d{4}-\d{2}-\d{2})\.json$")

RAW_COLUMNS = ["city", "estimated_no_people", "for_date", "file_date"]
SILVER_COLUMNS = ["city", "estimated_no_people", "date"]
TOURIST_KEY = ["city", "date"]
COUNT = "estimated_no_people"


def parse_tourist_file(key: str, body: bytes) -> pd.DataFrame:
    """Return one raw row per info[] element, values exactly as in the file (object dtype).

    Raises ValueError (naming the key) if the key has no valid date or the body is not a JSON
    object with an info list of objects.
    """
    match = _FILE_DATE.search(key)
    try:
        file_date = date.fromisoformat(match.group(1)).isoformat() if match else None
    except ValueError:
        file_date = None
    if file_date is None:
        raise ValueError(f"No YYYY-MM-DD date in tourist file name: {key!r}")

    try:
        data = json.loads(body.decode("utf-8"))
    # ValueError covers bad UTF-8, bad JSON and Python's own limits (e.g. ints over 4300 digits);
    # RecursionError: deeply nested JSON ("[[[[..."), which fits easily under the size cap. Only
    # our message (with the key) is raised, so nothing from the file reaches the log.
    except (ValueError, RecursionError):
        raise ValueError(f"Tourist file is not UTF-8 JSON: {key!r}") from None
    info = data.get("info") if isinstance(data, dict) else None
    if not isinstance(info, list) or not all(isinstance(item, dict) for item in info):
        raise ValueError(f"Tourist file has no list of city objects in 'info': {key!r}")

    rows = [
        {
            "city": item.get("name"),
            COUNT: item.get(COUNT),
            "for_date": data.get("for_date"),
            "file_date": file_date,
        }
        for item in info
    ]
    # object dtype keeps the JSON types as they are (an int stays int, a bool stays bool), so the
    # type check below sees what the file really contained.
    return pd.DataFrame(rows, columns=RAW_COLUMNS, dtype=object)


def _is_count(value) -> bool:
    # bool is a subclass of int in Python, but true/false is not a number of people. Python ints
    # are unbounded; one that does not fit int64 would fail the cast and with it the whole run.
    return isinstance(value, int) and not isinstance(value, bool) and abs(value) < INT64_LIMIT


# Longer than any real city name; also keeps a hostile ~64 KiB "name" out of silver.
MAX_CITY_LENGTH = 100


def _is_city(value) -> bool:
    """Text that can be stored and shown safely: valid Unicode (no lone surrogates, which JSON
    allows but UTF-8 does not), no control or invisible formatting characters (e.g. NUL, the
    right-to-left override), and not longer than any city name. Surrounding whitespace is fixed
    later, so it is ignored here."""
    if not isinstance(value, str):
        return False
    name = value.strip()
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return len(name) <= MAX_CITY_LENGTH and name.isprintable()


def _wrong_types(raw: pd.DataFrame) -> pd.Series:
    return ~raw["city"].map(_is_city).astype("bool") | ~raw[COUNT].map(_is_count).astype("bool")


def tourist_to_silver(raw: pd.DataFrame) -> tuple[pd.DataFrame, QualityReport]:
    """Turn raw tourist rows into the silver table (sorted by date, city) and its quality report.

    Dropped (reason):
        empty                  city, count or for_date missing or blank
        invalid_type           city is not valid printable text of <= 100 characters, or the
                               count is not an int64 (bool, float, text, too large)
        date_mismatch          for_date differs from the date in the file name
        out_of_range           negative count (zero is a valid count)
        conflicting_duplicate  one city has different counts on one day: all of them are dropped,
                               because nothing says which one is right
        duplicate              identical extra rows for one city and day (one is kept)
    Fixed: whitespace around the city name.
    """
    valid, dropped = drop_invalid(
        raw,
        [
            ("empty", lambda df: empty_values(df, ["city", COUNT, "for_date"])),
            ("invalid_type", _wrong_types),
            ("date_mismatch", lambda df: df["for_date"] != df["file_date"]),
        ],
    )
    typed = pd.DataFrame(
        {
            "city": valid["city"].astype("str").str.strip(),
            COUNT: valid[COUNT].astype("int64"),
            "date": valid["file_date"].astype("str"),
        },
        columns=SILVER_COLUMNS,
    )
    typed, dropped_range = drop_invalid(
        typed,
        [
            ("out_of_range", lambda df: out_of_range(df, {COUNT: (0, None)})),
            (
                "conflicting_duplicate",
                lambda df: df.groupby(TOURIST_KEY)[COUNT].transform("nunique") > 1,
            ),
        ],
    )
    unique = typed.drop_duplicates(TOURIST_KEY)
    dropped = {**dropped, **dropped_range}
    if len(unique) < len(typed):
        dropped["duplicate"] = len(typed) - len(unique)

    table = unique.sort_values(["date", "city"], kind="stable").reset_index(drop=True)
    return table, QualityReport(rows_in=len(raw), rows_out=len(table), dropped=dropped)
