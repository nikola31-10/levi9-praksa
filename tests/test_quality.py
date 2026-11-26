import math

import pandas as pd
import pytest

from quality import QualityReport, drop_invalid, empty_values, non_numeric, out_of_range

# --- QualityReport ---------------------------------------------------------------------------


def test_report_counts_dropped_rows():
    report = QualityReport(rows_in=10, rows_out=7, dropped={"empty": 2, "duplicate": 1})

    assert report.rows_dropped == 3


def test_report_as_dict_has_in_out_dropped_and_reasons():
    report = QualityReport(rows_in=5, rows_out=4, dropped={"out_of_range": 1})

    assert report.as_dict() == {
        "rows_in": 5,
        "rows_out": 4,
        "rows_dropped": 1,
        "dropped": {"out_of_range": 1},
    }


def test_report_rejects_counts_that_do_not_add_up():
    # rows_in must always equal rows_out + rows_dropped, or the log line lies.
    with pytest.raises(ValueError, match="add up"):
        QualityReport(rows_in=10, rows_out=7, dropped={"empty": 1})


def test_report_rejects_negative_counts():
    with pytest.raises(ValueError, match="negative"):
        QualityReport(rows_in=1, rows_out=2, dropped={"empty": -1})


# --- empty_values ----------------------------------------------------------------------------


def test_empty_values_flags_blank_and_missing_values():
    raw = pd.DataFrame({"a": ["1", "", "  ", None, "2"], "b": ["x", "y", "z", "w", float("nan")]})

    assert empty_values(raw, ["a", "b"]).tolist() == [False, True, True, True, True]


def test_empty_values_flags_null_marker_only_when_given():
    raw = pd.DataFrame({"a": ["None", "1"]})

    assert empty_values(raw, ["a"]).tolist() == [False, False]
    assert empty_values(raw, ["a"], null_text="None").tolist() == [True, False]


def test_empty_values_checks_only_the_listed_columns():
    raw = pd.DataFrame({"required": ["1", "2"], "nullable": ["None", ""]})

    assert empty_values(raw, ["required"], null_text="None").tolist() == [False, False]


# --- non_numeric -----------------------------------------------------------------------------


def test_non_numeric_flags_text_that_is_not_a_number():
    raw = pd.DataFrame({"a": ["1.5", "abc", "-3", "1e3", "nan", "inf"]})

    assert non_numeric(raw, ["a"]).tolist() == [False, True, False, False, True, True]


def test_non_numeric_integer_flags_fractions():
    raw = pd.DataFrame({"a": ["12", "12.5", "12.0", "x"]})

    assert non_numeric(raw, ["a"], integer=True).tolist() == [False, True, False, True]


def test_non_numeric_flags_a_row_if_any_column_is_bad():
    raw = pd.DataFrame({"a": ["1", "2"], "b": ["3", "four"]})

    assert non_numeric(raw, ["a", "b"]).tolist() == [False, True]


# --- out_of_range ----------------------------------------------------------------------------


def test_out_of_range_uses_inclusive_bounds():
    df = pd.DataFrame({"humidity": [0, 100, -1, 101, 50]})

    assert out_of_range(df, {"humidity": (0, 100)}).tolist() == [False, False, True, True, False]


def test_out_of_range_supports_open_bounds():
    df = pd.DataFrame({"speed": [-0.1, 0.0, 1e9]})

    assert out_of_range(df, {"speed": (0, None)}).tolist() == [True, False, False]


def test_out_of_range_ignores_missing_values():
    # Nullable columns (e.g. pm1_0) are checked for emptiness elsewhere, not here.
    df = pd.DataFrame({"pm1_0": [math.nan, 5.0]})

    assert out_of_range(df, {"pm1_0": (0, 1000)}).tolist() == [False, False]


# --- drop_invalid ----------------------------------------------------------------------------


def test_drop_invalid_removes_bad_rows_and_counts_them_by_reason():
    df = pd.DataFrame({"v": [1, -1, 2, 99]})
    checks = [
        ("negative", lambda d: d["v"] < 0),
        ("too_big", lambda d: d["v"] > 10),
    ]

    clean, dropped = drop_invalid(df, checks)

    assert clean["v"].tolist() == [1, 2]
    assert dropped == {"negative": 1, "too_big": 1}


def test_drop_invalid_counts_each_row_under_its_first_failed_check_only():
    df = pd.DataFrame({"v": [-50, 1]})
    checks = [
        ("negative", lambda d: d["v"] < 0),
        ("too_small", lambda d: d["v"] < -10),
    ]

    _, dropped = drop_invalid(df, checks)

    assert dropped == {"negative": 1}


def test_drop_invalid_runs_later_checks_only_on_remaining_rows():
    # The second check would crash on text; the first one removes it before.
    df = pd.DataFrame({"v": ["x", "3"]})
    checks = [
        ("non_numeric", lambda d: ~d["v"].str.isdigit()),
        ("too_big", lambda d: d["v"].astype(int) > 10),
    ]

    clean, dropped = drop_invalid(df, checks)

    assert clean["v"].tolist() == ["3"]
    assert dropped == {"non_numeric": 1}


def test_drop_invalid_leaves_out_reasons_without_dropped_rows():
    df = pd.DataFrame({"v": [1, 2]})

    clean, dropped = drop_invalid(df, [("negative", lambda d: d["v"] < 0)])

    assert len(clean) == 2
    assert dropped == {}


def test_drop_invalid_does_not_change_input():
    df = pd.DataFrame({"v": [1, -1]})
    before = df.copy()

    drop_invalid(df, [("negative", lambda d: d["v"] < 0)])

    pd.testing.assert_frame_equal(df, before)


def test_non_numeric_integer_flags_values_outside_int64():
    raw = pd.DataFrame({"a": ["9223372036854775807", "9" * 30, "-" + "9" * 30, "12"]})

    # 2**63 - 1 is not exactly representable as float64, so it is rejected too: no real value is
    # anywhere near it (time_nano today is ~1.6e18).
    assert non_numeric(raw, ["a"], integer=True).tolist() == [True, True, True, False]


def test_empty_values_handles_text_that_is_not_valid_unicode():
    # A lone surrogate from JSON ("\ud800") cannot be encoded; converting it to a pandas string
    # used to raise UnicodeEncodeError and fail the whole run.
    raw = pd.DataFrame({"a": ["\ud800", "", None, 5]}, dtype=object)

    assert empty_values(raw, ["a"]).tolist() == [False, True, True, False]
