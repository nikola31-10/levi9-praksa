"""Pure helpers for the DP-12 forecast notebook (``analysis/forecast.ipynb``); no AWS.

A forecast is made on day *t* for day *t+1*. ``make_pairs`` turns the gold table (one row per
Lviv local day) into one row per (today, tomorrow) pair with only what is known on day *t*:
today's value of the target, today's tourists and temperature, a time index and whether tomorrow
is a weekend (the calendar is known in advance). Tomorrow's tourists or weather are never used.

The baseline predicts today's value. The model is ordinary least squares with an intercept,
fitted on the training pairs only; features that are constant (within ``TOLERANCE``) or a linear
combination of earlier features in the training set are dropped and reported, so the fit never
depends on how the solver splits weight between collinear columns.

``compare`` calls a difference in MAE below ``TOLERANCE`` a tie, and a target that is constant in
the evaluated rows "not assessable": the gold PM values differ only by float noise (≈ 1e-14, its
exact value depends on how many hours were averaged; ``docs/data-profile.md`` §4.1 and §8).
``TOLERANCE`` is absolute; that fits the units used here (µg/m³, people, °C), not a target measured
in units of 1e-9 or smaller. Missing dates or values raise instead of producing a quiet NaN verdict.
"""

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

TOLERANCE = 1e-9

FEATURES = [
    "today_value",
    "today_tourists",
    "today_temperature",
    "day_index",
    "tomorrow_is_weekend",
]


def make_pairs(daily: pd.DataFrame, target: str) -> pd.DataFrame:
    """Return one row per day that has a next day: day-*t* features and ``y`` = target on *t+1*.

    Raises ``ValueError`` if the dates are not consecutive (a gap would turn a 2-day-ahead value
    into "tomorrow") or contain duplicates.
    """
    frame = daily.assign(date=pd.to_datetime(daily["date"])).sort_values("date")
    if frame["date"].isna().any():
        raise ValueError("missing date in the input")
    for column in (target, "tourists", "temperature_avg"):
        if frame[column].isna().any():
            raise ValueError(f"missing values in {column}")
    steps = frame["date"].diff().dropna()
    if (steps != pd.Timedelta(days=1)).any():
        raise ValueError("dates must be consecutive days without duplicates")

    today = frame.iloc[:-1].reset_index(drop=True)
    tomorrow = frame.iloc[1:].reset_index(drop=True)
    first = frame["date"].iloc[0]
    return pd.DataFrame(
        {
            "date": today["date"].dt.date,
            "next_date": tomorrow["date"].dt.date,
            "today_value": today[target],
            "today_tourists": today["tourists"],
            "today_temperature": today["temperature_avg"],
            "day_index": (today["date"] - first).dt.days,
            "tomorrow_is_weekend": (tomorrow["date"].dt.day_of_week >= 5).astype(int),
            "y": tomorrow[target],
        }
    )


def time_split(pairs: pd.DataFrame, test_size: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Split chronologically: the last ``test_size`` pairs are the test set, the rest train."""
    if not 0 < test_size < len(pairs):
        raise ValueError(f"test_size must be between 1 and {len(pairs) - 1}, got {test_size}")
    ordered = pairs.sort_values("date").reset_index(drop=True)
    return ordered.iloc[:-test_size].copy(), ordered.iloc[-test_size:].copy()


def baseline_predict(pairs: pd.DataFrame) -> pd.Series:
    """Naive forecast: tomorrow = today."""
    return pairs["today_value"].astype(float)


@dataclass
class LinearModel:
    """An OLS fit: the features actually used, their coefficients and why others were dropped."""

    features: list[str]
    intercept: float
    coefficients: list[float]
    dropped: dict[str, str] = field(default_factory=dict)


def fit_linear(train: pd.DataFrame, features: list[str]) -> LinearModel:
    """Fit ``y`` on ``features`` with an intercept (least squares), on the training rows only."""
    used: list[str] = []
    dropped: dict[str, str] = {}
    for name in features:
        column = train[name].astype(float)
        if column.max() - column.min() <= TOLERANCE:
            dropped[name] = "constant in train"
            continue
        if _depends_on(train, used, name):
            dropped[name] = "linear combination of earlier features"
            continue
        used.append(name)

    design = np.column_stack([np.ones(len(train)), train[used].to_numpy(dtype=float)])
    solution, *_ = np.linalg.lstsq(design, train["y"].to_numpy(dtype=float), rcond=None)
    return LinearModel(used, float(solution[0]), [float(c) for c in solution[1:]], dropped)


def _depends_on(train: pd.DataFrame, used: list[str], name: str) -> bool:
    """True if ``name`` (plus an intercept) is a linear combination of the ``used`` columns.

    Columns are centred (which absorbs the intercept) and scaled to unit spread first, so the rank
    test does not depend on the units of a feature.
    """
    columns = train[[*used, name]].to_numpy(dtype=float)
    centred = columns - columns.mean(axis=0)
    scaled = centred / np.abs(centred).max(axis=0)
    return np.linalg.matrix_rank(scaled) < len(used) + 1


def predict_linear(model: LinearModel, frame: pd.DataFrame) -> pd.Series:
    """Predict with a fitted model."""
    values = frame[model.features].to_numpy(dtype=float) @ np.array(model.coefficients)
    return pd.Series(values + model.intercept, index=frame.index)


def mae(actual: pd.Series, predicted: pd.Series) -> float:
    """Mean absolute error."""
    if len(actual) != len(predicted):
        raise ValueError(f"length differs: {len(actual)} actual vs {len(predicted)} predicted")
    errors = np.asarray(actual, float) - np.asarray(predicted, float)
    if np.isnan(errors).any():
        raise ValueError("missing values in actual or predicted")
    return float(np.mean(np.abs(errors)))


def compare(
    baseline_mae: float,
    model_mae: float,
    actual: pd.Series | None = None,
    tolerance: float = TOLERANCE,
) -> str:
    """Verdict on two MAEs; a difference within ``tolerance`` is a tie (float noise, not skill).

    With ``actual`` (the evaluated target values) a target whose spread is within ``tolerance`` is
    "not assessable": there is nothing to forecast, so neither MAE says anything about skill.
    """
    if np.isnan(baseline_mae) or np.isnan(model_mae):
        raise ValueError("MAE is NaN")
    if actual is not None and actual.isna().any():
        raise ValueError("missing values in actual")
    if actual is not None and actual.max() - actual.min() <= tolerance:
        return "not assessable (constant target)"
    if abs(baseline_mae - model_mae) <= tolerance:
        return "tie"
    return "model better" if model_mae < baseline_mae else "baseline better"
