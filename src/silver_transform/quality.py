"""Pure data quality checks shared by all silver tables.

A check is a function from a DataFrame to a boolean Series (True = bad row). `drop_invalid` runs a
list of named checks in order, removes the rows that fail and counts them per reason, so the
handler can log how many rows came in, went out and were dropped (and why). Nothing here touches
AWS and no input is ever mutated.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

Check = Callable[[pd.DataFrame], pd.Series]

# Integers in silver are int64 (Glue bigint): |value| must stay below 2**63.
INT64_LIMIT = 2**63


@dataclass(frozen=True)
class QualityReport:
    """Row counts of one silver table: rows_in == rows_out + sum(dropped.values())."""

    rows_in: int
    rows_out: int
    dropped: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if min([self.rows_in, self.rows_out, *self.dropped.values()]) < 0:
            raise ValueError(f"Quality counts must not be negative: {self}")
        if self.rows_in != self.rows_out + self.rows_dropped:
            raise ValueError(f"Quality counts do not add up: {self}")

    @property
    def rows_dropped(self) -> int:
        return sum(self.dropped.values())

    def as_dict(self) -> dict:
        return {
            "rows_in": self.rows_in,
            "rows_out": self.rows_out,
            "rows_dropped": self.rows_dropped,
            "dropped": dict(self.dropped),
        }


def empty_values(
    raw: pd.DataFrame, columns: Sequence[str], null_text: str | None = None
) -> pd.Series:
    """Rows where any listed column is missing, blank, or equal to the source's null marker.

    Checked value by value instead of converting the column to a pandas string: that conversion
    fails on text that is not valid Unicode (e.g. a lone surrogate from JSON) and would take the
    whole run down instead of leaving the row to a later type check.
    """
    blank = {"", null_text} if null_text is not None else {""}

    def is_empty(value) -> bool:
        if isinstance(value, str):
            return value.strip() in blank
        return value is None or value is pd.NA or (isinstance(value, float) and np.isnan(value))

    bad = pd.Series(False, index=raw.index)
    for column in columns:
        bad |= raw[column].map(is_empty, na_action=None).astype("bool")
    return bad


def non_numeric(raw: pd.DataFrame, columns: Sequence[str], *, integer: bool = False) -> pd.Series:
    """Rows where any listed column is not a finite number (or not a whole number if integer).

    Text such as "nan" or "inf" parses as a float but is no measurement, so it counts as bad too.
    """
    bad = pd.Series(False, index=raw.index)
    for column in columns:
        numbers = pd.to_numeric(raw[column], errors="coerce").astype("float64")
        column_bad = ~np.isfinite(numbers)
        if integer:
            # Outside int64 the cast to the silver type would fail the whole run (OverflowError).
            column_bad |= (numbers != np.floor(numbers)) | (numbers.abs() >= INT64_LIMIT)
        bad |= column_bad
    return bad


Bounds = tuple[float | None, float | None]


def out_of_range(df: pd.DataFrame, ranges: dict[str, Bounds]) -> pd.Series:
    """Rows where any column is outside its inclusive (low, high) bounds; None = no bound.

    Missing values are not out of range: emptiness is a separate check.
    """
    bad = pd.Series(False, index=df.index)
    for column, (low, high) in ranges.items():
        if low is not None:
            bad |= df[column] < low
        if high is not None:
            bad |= df[column] > high
    return bad


def drop_invalid(
    df: pd.DataFrame, checks: Sequence[tuple[str, Check]]
) -> tuple[pd.DataFrame, dict[str, int]]:
    """Remove the rows that fail any check; return the clean rows and the count per reason.

    Checks run in order on the rows still left, so each dropped row is counted once (under its
    first failed check) and a later check may assume the earlier ones passed (e.g. a range check
    after the numeric check). Reasons that dropped nothing are left out.
    """
    clean = df
    dropped: dict[str, int] = {}
    for reason, check in checks:
        bad = check(clean).astype("bool")
        if bad.any():
            dropped[reason] = int(bad.sum())
            clean = clean[~bad]
    return clean, dropped
