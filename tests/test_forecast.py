"""Tests for analysis/forecast.py (DP-12): pairs, split, baseline, OLS, MAE and the verdict."""

import numpy as np
import pandas as pd
import pytest

from forecast import (
    FEATURES,
    baseline_predict,
    compare,
    fit_linear,
    mae,
    make_pairs,
    predict_linear,
    time_split,
)

# Target and features follow different patterns, so a mix-up of columns cannot go unnoticed.
PM25 = [20.0, 23.0, 21.0, 26.0, 22.0, 25.0, 24.0, 28.0, 27.0, 29.0]
TOURISTS = [1000, 1500, 1200, 1700, 900, 1100, 1300, 1600, 1400, 1800]
TEMPERATURE = [5.0, 3.0, 8.0, 1.0, 6.0, 2.0, 7.0, 4.0, 9.0, 0.0]


def daily(n=6, start="2022-04-01", **columns):
    """A gold-like daily frame with n (<= 10) consecutive dates (2022-04-01 is a Friday)."""
    frame = pd.DataFrame(
        {
            "date": pd.date_range(start, periods=n, freq="D").date,
            "pm25_avg": PM25[:n],
            "tourists": TOURISTS[:n],
            "temperature_avg": TEMPERATURE[:n],
        }
    )
    for name, values in columns.items():
        frame[name] = values
    return frame


# --- make_pairs ---------------------------------------------------------------------------------


def test_make_pairs_uses_today_features_and_tomorrow_target():
    pairs = make_pairs(daily(4), "pm25_avg")

    assert len(pairs) == 3
    first = pairs.iloc[0]
    assert str(first["date"]) == "2022-04-01"
    assert str(first["next_date"]) == "2022-04-02"
    assert first["today_value"] == 20
    assert first["y"] == 23
    assert first["today_tourists"] == 1000
    assert first["today_temperature"] == 5
    assert first["day_index"] == 0
    assert pairs["day_index"].tolist() == [0, 1, 2]


def test_make_pairs_has_only_features_known_on_the_forecast_day():
    pairs = make_pairs(daily(4), "pm25_avg")

    assert FEATURES == [
        "today_value",
        "today_tourists",
        "today_temperature",
        "day_index",
        "tomorrow_is_weekend",
    ]
    assert list(pairs.columns) == ["date", "next_date", *FEATURES, "y"]


def test_make_pairs_flags_weekend_of_tomorrow():
    # 2022-04-01 Fri -> tomorrow Sat; 04-02 Sat -> Sun; 04-03 Sun -> Mon
    pairs = make_pairs(daily(4), "pm25_avg")

    assert pairs["tomorrow_is_weekend"].tolist() == [1, 1, 0]


def test_make_pairs_sorts_unsorted_input():
    frame = daily(4).iloc[[2, 0, 3, 1]]

    pairs = make_pairs(frame, "pm25_avg")

    assert pairs["y"].tolist() == [23, 21, 26]


def test_make_pairs_rejects_a_gap_in_dates():
    frame = daily(5).drop(index=2)

    with pytest.raises(ValueError, match="consecutive"):
        make_pairs(frame, "pm25_avg")


def test_make_pairs_rejects_duplicate_dates():
    frame = pd.concat([daily(3), daily(3).iloc[[1]]])

    with pytest.raises(ValueError, match="consecutive"):
        make_pairs(frame, "pm25_avg")


def test_make_pairs_rejects_a_missing_date():
    frame = daily(4)
    frame["date"] = frame["date"].astype(object)
    frame.loc[2, "date"] = None

    with pytest.raises(ValueError, match="missing date"):
        make_pairs(frame, "pm25_avg")


@pytest.mark.parametrize("column", ["pm25_avg", "tourists", "temperature_avg"])
def test_make_pairs_rejects_missing_values(column):
    frame = daily(4)
    frame[column] = frame[column].astype(float)
    frame.loc[1, column] = np.nan

    with pytest.raises(ValueError, match=f"missing values in {column}"):
        make_pairs(frame, "pm25_avg")


# --- time_split ---------------------------------------------------------------------------------


def test_time_split_puts_the_last_days_in_test():
    pairs = make_pairs(daily(10), "pm25_avg")

    train, test = time_split(pairs, test_size=3)

    assert len(train) == 6 and len(test) == 3
    assert train["date"].max() < test["date"].min()
    assert test["y"].tolist() == [28, 27, 29]


@pytest.mark.parametrize("test_size", [0, 9, 10])
def test_time_split_rejects_sizes_that_leave_a_side_empty(test_size):
    pairs = make_pairs(daily(10), "pm25_avg")

    with pytest.raises(ValueError, match="test_size"):
        time_split(pairs, test_size=test_size)


# --- baseline -----------------------------------------------------------------------------------


def test_baseline_predicts_today_value():
    pairs = make_pairs(daily(4), "pm25_avg")

    assert baseline_predict(pairs).tolist() == [20, 23, 21]


# --- fit_linear / predict_linear ----------------------------------------------------------------


def test_fit_linear_recovers_known_coefficients():
    rng = np.random.default_rng(0)
    frame = pd.DataFrame({"a": rng.normal(size=30), "b": rng.normal(size=30)})
    frame["y"] = 3 + 2 * frame["a"] - 0.5 * frame["b"]

    model = fit_linear(frame, ["a", "b"])

    assert model.features == ["a", "b"]
    assert model.intercept == pytest.approx(3)
    assert model.coefficients == pytest.approx([2, -0.5])
    assert predict_linear(model, frame).to_numpy() == pytest.approx(frame["y"].to_numpy())


def test_fit_linear_drops_constant_features_within_tolerance():
    frame = pd.DataFrame(
        {
            "flat": [28.43, 28.429999999999993, 28.43, 28.43],  # float noise only
            "a": [1.0, 2.0, 3.0, 4.0],
        }
    )
    frame["y"] = 5 * frame["a"]

    model = fit_linear(frame, ["flat", "a"])

    assert model.features == ["a"]
    assert model.dropped == {"flat": "constant in train"}
    assert model.coefficients == pytest.approx([5])


def test_fit_linear_drops_a_feature_identical_to_an_earlier_one():
    frame = pd.DataFrame({"a": [1.0, 2.0, 3.0, 5.0], "b": [1.0, 2.0, 3.0, 5.0]})
    frame["y"] = 2 * frame["a"] + 1

    model = fit_linear(frame, ["a", "b"])

    assert model.features == ["a"]
    assert model.dropped == {"b": "linear combination of earlier features"}


def test_fit_linear_drops_a_scaled_copy_and_a_sum_of_earlier_features():
    rng = np.random.default_rng(1)
    frame = pd.DataFrame({"a": rng.normal(size=20), "b": rng.normal(size=20)})
    frame["two_a"] = 2 * frame["a"]
    frame["a_plus_b"] = frame["a"] + frame["b"]
    frame["y"] = 1 + frame["a"] + 3 * frame["b"]

    model = fit_linear(frame, ["a", "two_a", "b", "a_plus_b"])

    assert model.features == ["a", "b"]
    assert set(model.dropped) == {"two_a", "a_plus_b"}
    assert model.coefficients == pytest.approx([1, 3])


def test_fit_linear_keeps_large_features_that_differ_slightly():
    a = np.array([100_000.0, 100_010.0, 100_020.0, 100_035.0, 100_040.0])
    frame = pd.DataFrame({"a": a, "b": a + np.array([0.5, -0.5, 0.0, 1.0, -1.0])})
    frame["y"] = frame["b"] - frame["a"]

    model = fit_linear(frame, ["a", "b"])

    assert model.features == ["a", "b"]


def test_fit_linear_with_every_feature_dropped_predicts_the_train_mean():
    frame = pd.DataFrame({"flat": [1.0, 1.0, 1.0], "y": [1.0, 2.0, 6.0]})

    model = fit_linear(frame, ["flat"])

    assert model.features == []
    assert predict_linear(model, frame).tolist() == pytest.approx([3, 3, 3])


# --- mae / compare ------------------------------------------------------------------------------


def test_mae():
    assert mae(pd.Series([1.0, 2.0, 3.0]), pd.Series([2.0, 2.0, 1.0])) == pytest.approx(1)


def test_mae_rejects_different_lengths():
    with pytest.raises(ValueError, match="length"):
        mae(pd.Series([1.0]), pd.Series([1.0, 2.0]))


def test_mae_rejects_missing_values():
    with pytest.raises(ValueError, match="missing"):
        mae(pd.Series([1.0, np.nan]), pd.Series([1.0, 2.0]))


@pytest.mark.parametrize(
    ("baseline", "model", "verdict"),
    [
        (2.0, 1.0, "model better"),
        (1.0, 2.0, "baseline better"),
        (3e-15, 1e-15, "tie"),
        (1.0, 1.0 + 1e-12, "tie"),
    ],
)
def test_compare_reports_a_tie_below_tolerance(baseline, model, verdict):
    assert compare(baseline, model) == verdict


def test_compare_rejects_nan():
    with pytest.raises(ValueError, match="NaN"):
        compare(float("nan"), 1.0)
    with pytest.raises(ValueError, match="NaN"):
        compare(1.0, float("nan"))


def test_compare_with_a_constant_target_is_not_assessable():
    actual = pd.Series([28.43, 28.429999999999993, 28.430000000000003])

    assert compare(0.0, 5.0, actual=actual) == "not assessable (constant target)"


def test_compare_with_a_varying_target_gives_the_normal_verdict():
    assert compare(2.0, 1.0, actual=pd.Series([1.0, 5.0])) == "model better"


def test_compare_rejects_missing_values_in_actual():
    with pytest.raises(ValueError, match="missing values in actual"):
        compare(1.0, 2.0, actual=pd.Series([28.43, np.nan]))
