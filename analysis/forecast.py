"""Pure helpers for the DP-12 forecast notebook (``analysis/forecast.ipynb``); no AWS.

A forecast is made on day *t* for day *t+1*. ``make_pairs`` turns the gold table (one row per
Lviv local day) into one row per (today, tomorrow) pair with only what is known on day *t*:
today's value of the target, today's tourists and temperature, a time index and whether tomorrow
is a weekend (the calendar is known in advance). Tomorrow's tourists or weather are never used.

The baseline predicts today's value. The model is ordinary least squares with an intercept,
fitted on the training pairs only; features that are constant (within ``TOLERANCE``) or identical
to an earlier feature in the training set are dropped and reported, instead of being hidden by
the least-squares solver. ``compare`` calls a difference in MAE below ``TOLERANCE`` a tie: the
gold PM values differ only by float noise (≈ 1e-14, ``docs/data-profile.md`` §4.1 and §8).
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
        twin = next((u for u in used if np.allclose(column, train[u].astype(float))), None)
        if twin is not None:
            dropped[name] = f"same as {twin}"
            continue
        used.append(name)

    design = np.column_stack([np.ones(len(train)), train[used].to_numpy(dtype=float)])
    solution, *_ = np.linalg.lstsq(design, train["y"].to_numpy(dtype=float), rcond=None)
    return LinearModel(used, float(solution[0]), [float(c) for c in solution[1:]], dropped)


def predict_linear(model: LinearModel, frame: pd.DataFrame) -> pd.Series:
    """Predict with a fitted model."""
    values = frame[model.features].to_numpy(dtype=float) @ np.array(model.coefficients)
    return pd.Series(values + model.intercept, index=frame.index)


def mae(actual: pd.Series, predicted: pd.Series) -> float:
    """Mean absolute error."""
    if len(actual) != len(predicted):
        raise ValueError(f"length differs: {len(actual)} actual vs {len(predicted)} predicted")
    return float(np.mean(np.abs(np.asarray(actual, float) - np.asarray(predicted, float))))


def compare(baseline_mae: float, model_mae: float, tolerance: float = TOLERANCE) -> str:
    """Verdict on two MAEs; a difference within ``tolerance`` is a tie (float noise, not skill)."""
    if abs(baseline_mae - model_mae) <= tolerance:
        return "tie"
    return "model better" if model_mae < baseline_mae else "baseline better"
