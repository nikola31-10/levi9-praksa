"""Pure transformations from raw bronze rows to the typed silver schema.

Nothing here touches AWS: every function takes and returns plain values or DataFrames, never
mutates its input, and always returns the same output for the same input.
"""

import pandas as pd

MS_TO_KMH = 3.6  # 1 m/s = 3600 m / 1000 m per hour


def ms_to_kmh(speed: pd.Series) -> pd.Series:
    """Convert speeds from m/s to km/h; missing values stay missing."""
    return speed * MS_TO_KMH
