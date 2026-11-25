"""Pure transformations from raw bronze rows to the typed silver schema.

Nothing here touches AWS: every function takes and returns plain values or DataFrames, never
mutates its input, and always returns the same output for the same input.
"""

import re

import pandas as pd

MS_TO_KMH = 3.6  # 1 m/s = 3600 m / 1000 m per hour

# Firehose file names: levi9-hack9-<dataset>-firehose-<n>-YYYY-MM-DD-HH-MM-SS-<uuid>; the timestamp
# is the delivery time in UTC (not the measurement time).
_DELIVERY_TIME = re.compile(r"-firehose-\d+-(\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2})-[^/]*$")


def ms_to_kmh(speed: pd.Series) -> pd.Series:
    """Convert speeds from m/s to km/h; missing values stay missing."""
    return speed * MS_TO_KMH


def parse_delivery_time(key: str) -> pd.Timestamp:
    """Return the UTC delivery time encoded in a Firehose file name (the last part of the key).

    Raises ValueError for any other name: ordering duplicates by a guessed time would silently
    keep the wrong row.
    """
    match = _DELIVERY_TIME.search(key)
    if match is None:
        raise ValueError(f"No Firehose delivery time in file name: {key!r}")
    return pd.to_datetime(match.group(1), format="%Y-%m-%d-%H-%M-%S", utc=True)
