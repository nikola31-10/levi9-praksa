import math

import pandas as pd
import pytest

import transforms

# --- ms_to_kmh ---------------------------------------------------------------------------------


def test_ms_to_kmh_multiplies_by_3_6():
    speeds = pd.Series([1.0, 10.71, 0.0])

    result = transforms.ms_to_kmh(speeds)

    assert result.tolist() == pytest.approx([3.6, 38.556, 0.0])


def test_ms_to_kmh_keeps_missing_values_missing():
    result = transforms.ms_to_kmh(pd.Series([float("nan")]))

    assert math.isnan(result.iloc[0])


def test_ms_to_kmh_does_not_change_input():
    speeds = pd.Series([2.0])

    transforms.ms_to_kmh(speeds)

    assert speeds.tolist() == [2.0]
