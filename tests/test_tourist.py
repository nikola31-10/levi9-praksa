import json

import pandas as pd
import pytest

import tourist

KEY = "bronze/tourist/2022-04-01.json"

# The real bronze response for 2022-04-01 (docs/data-profile.md §1).
GOOD_INFO = [
    {"name": "Beograd", "estimated_no_people": 38143},
    {"name": "Novi Sad", "estimated_no_people": 18989},
    {"name": "Iași", "estimated_no_people": 12369},
    {"name": "Kyiv", "estimated_no_people": 30714},
    {"name": "Lviv", "estimated_no_people": 19709},
]


def _body(info: list, for_date: str = "2022-04-01") -> bytes:
    return json.dumps({"for_date": for_date, "info": info}, ensure_ascii=False).encode("utf-8")


def _silver(*files: tuple[str, bytes]):
    raw = pd.concat(
        [tourist.parse_tourist_file(key, body) for key, body in files], ignore_index=True
    )
    return tourist.tourist_to_silver(raw)


# --- parse_tourist_file + tourist_to_silver: the good path -------------------------------------


def test_one_row_per_city_and_day():
    table, report = _silver((KEY, _body(GOOD_INFO)))

    assert list(table.columns) == ["city", "estimated_no_people", "date"]
    assert table["city"].tolist() == ["Beograd", "Iași", "Kyiv", "Lviv", "Novi Sad"]
    assert table["date"].tolist() == ["2022-04-01"] * 5
    assert report.as_dict() == {"rows_in": 5, "rows_out": 5, "rows_dropped": 0, "dropped": {}}


def test_counts_are_integers():
    table, _ = _silver((KEY, _body(GOOD_INFO)))

    assert str(table["estimated_no_people"].dtype) == "int64"
    assert table.loc[table["city"] == "Lviv", "estimated_no_people"].item() == 19709


def test_rows_are_sorted_by_date_then_city():
    table, _ = _silver(
        ("bronze/tourist/2022-04-02.json", _body(GOOD_INFO[:2], "2022-04-02")),
        (KEY, _body(GOOD_INFO[:2])),
    )

    assert list(zip(table["date"], table["city"], strict=True)) == [
        ("2022-04-01", "Beograd"),
        ("2022-04-01", "Novi Sad"),
        ("2022-04-02", "Beograd"),
        ("2022-04-02", "Novi Sad"),
    ]


def test_zero_visitors_is_a_valid_count():
    table, report = _silver((KEY, _body([{"name": "Lviv", "estimated_no_people": 0}])))

    assert table["estimated_no_people"].tolist() == [0]
    assert report.rows_dropped == 0


def test_whitespace_around_city_name_is_fixed():
    table, _ = _silver((KEY, _body([{"name": "  Lviv ", "estimated_no_people": 1}])))

    assert table["city"].tolist() == ["Lviv"]


# --- deliberately bad rows ---------------------------------------------------------------------


def _assert_only_lviv_kept(table: pd.DataFrame, report, reason: str, dropped: int = 1) -> None:
    assert table["city"].tolist() == ["Lviv"]
    assert report.as_dict() == {
        "rows_in": 1 + dropped,
        "rows_out": 1,
        "rows_dropped": dropped,
        "dropped": {reason: dropped},
    }


LVIV = {"name": "Lviv", "estimated_no_people": 19709}


@pytest.mark.parametrize(
    ("bad", "reason"),
    [
        ({"name": "Kyiv", "estimated_no_people": -5}, "out_of_range"),  # negative visitors
        ({"name": "", "estimated_no_people": 100}, "empty"),
        ({"name": "   ", "estimated_no_people": 100}, "empty"),
        ({"estimated_no_people": 100}, "empty"),  # no name at all
        ({"name": "Kyiv", "estimated_no_people": None}, "empty"),
        ({"name": "Kyiv"}, "empty"),  # no count at all
        ({"name": "Kyiv", "estimated_no_people": 12.5}, "invalid_type"),
        ({"name": "Kyiv", "estimated_no_people": "300"}, "invalid_type"),  # text, not a number
        ({"name": "Kyiv", "estimated_no_people": True}, "invalid_type"),  # bool is not a count
        ({"name": 42, "estimated_no_people": 100}, "invalid_type"),
    ],
)
def test_bad_row_is_dropped(bad, reason):
    table, report = _silver((KEY, _body([LVIV, bad])))

    _assert_only_lviv_kept(table, report, reason)


def test_rows_with_for_date_other_than_the_file_date_are_dropped():
    # The file name is the date it was requested for; a different for_date cannot be trusted.
    table, report = _silver(
        (KEY, _body([LVIV])),
        ("bronze/tourist/2022-04-02.json", _body([LVIV, {**LVIV, "name": "Kyiv"}], "2022-04-03")),
    )

    assert table["date"].tolist() == ["2022-04-01"]
    assert report.as_dict()["dropped"] == {"date_mismatch": 2}


def test_rows_without_for_date_are_dropped():
    body = json.dumps({"info": [LVIV]}).encode("utf-8")

    table, report = _silver((KEY, _body([LVIV])), ("bronze/tourist/2022-04-02.json", body))

    assert table["date"].tolist() == ["2022-04-01"]
    assert report.as_dict()["dropped"] == {"empty": 1}


def test_identical_duplicate_city_keeps_one_row():
    table, report = _silver((KEY, _body([LVIV, dict(LVIV)])))

    _assert_only_lviv_kept(table, report, "duplicate")


def test_conflicting_duplicate_city_drops_all_its_rows():
    # Two different counts for Lviv on one day: nothing says which one is right.
    kyiv = {"name": "Kyiv", "estimated_no_people": 30714}
    table, report = _silver((KEY, _body([kyiv, LVIV, {**LVIV, "estimated_no_people": 99999}])))

    assert table["city"].tolist() == ["Kyiv"]
    assert report.as_dict()["dropped"] == {"conflicting_duplicate": 2}


def test_only_bad_rows_give_an_empty_table():
    table, report = _silver((KEY, _body([{"name": "Lviv", "estimated_no_people": -1}])))

    assert table.empty
    assert list(table.columns) == ["city", "estimated_no_people", "date"]
    assert report.rows_out == 0


def test_does_not_change_input():
    raw = tourist.parse_tourist_file(KEY, _body([{"name": " Lviv ", "estimated_no_people": 1}]))
    before = raw.copy()

    tourist.tourist_to_silver(raw)

    pd.testing.assert_frame_equal(raw, before)


# --- parse_tourist_file: files that are not a tourist response ---------------------------------


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"\xff\xfe",  # not UTF-8
        b"[1, 2, 3]",  # JSON, but not an object
        b'{"for_date": "2022-04-01"}',  # no info
        b'{"for_date": "2022-04-01", "info": {"name": "Lviv"}}',  # info is not a list
        b'{"for_date": "2022-04-01", "info": ["Lviv"]}',  # an element is not an object
    ],
)
def test_parse_rejects_a_file_that_is_not_a_tourist_response(body):
    with pytest.raises(ValueError, match="2022-04-01.json"):
        tourist.parse_tourist_file(KEY, body)


@pytest.mark.parametrize(
    "key", ["bronze/tourist/01-04-2022.json", "bronze/tourist/2022-04-01.txt", "bronze/tourist/x"]
)
def test_parse_rejects_a_key_without_a_date(key):
    with pytest.raises(ValueError, match="date"):
        tourist.parse_tourist_file(key, _body(GOOD_INFO))


def test_parse_keeps_the_file_date_and_raw_values():
    raw = tourist.parse_tourist_file(KEY, _body([{"name": "Iași", "estimated_no_people": 12369}]))

    assert raw.to_dict("records") == [
        {
            "city": "Iași",
            "estimated_no_people": 12369,
            "for_date": "2022-04-01",
            "file_date": "2022-04-01",
        }
    ]


# --- hardening (security pass): one hostile value must not fail the whole run -------------------


def test_parse_rejects_deeply_nested_json_as_a_bad_file():
    # json.loads raises RecursionError (not ValueError) here; the file must still just be skipped.
    with pytest.raises(ValueError, match="2022-04-01.json"):
        tourist.parse_tourist_file(KEY, b"[" * 50_000)


def test_count_too_large_for_int64_is_dropped_not_crashing():
    table, report = _silver((KEY, _body([LVIV, {"name": "Kyiv", "estimated_no_people": 10**30}])))

    _assert_only_lviv_kept(table, report, "invalid_type")


# --- review findings (code review + security audit) --------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        {"name": "\ud800", "estimated_no_people": 1},  # lone surrogate: valid JSON, not valid text
        {"name": "Kyiv", "estimated_no_people": "\ud800"},
        {"name": "Ky\x00iv", "estimated_no_people": 1},  # control character inside the name
        {"name": "\u202eviyK", "estimated_no_people": 1},  # right-to-left override
        {"name": "K" * 101, "estimated_no_people": 1},  # longer than any city name
    ],
)
def test_city_or_count_that_is_not_valid_text_is_dropped_not_crashing(bad):
    body = json.dumps({"for_date": "2022-04-01", "info": [LVIV, bad]}).encode("ascii")

    table, report = _silver((KEY, body))

    _assert_only_lviv_kept(table, report, "invalid_type")


def test_for_date_that_is_not_valid_text_is_dropped_not_crashing():
    body = json.dumps({"for_date": "\ud800", "info": [LVIV]}).encode("ascii")

    table, report = _silver((KEY, _body([LVIV])), ("bronze/tourist/2022-04-02.json", body))

    assert table["date"].tolist() == ["2022-04-01"]
    assert report.as_dict()["dropped"] == {"date_mismatch": 1}


def test_trailing_newline_in_city_is_fixed_like_other_whitespace():
    table, _ = _silver((KEY, _body([{"name": "Lviv\n", "estimated_no_people": 1}])))

    assert table["city"].tolist() == ["Lviv"]


def test_parse_wraps_python_json_errors_in_its_own_message():
    # Python's own text (e.g. the 4300-digit int limit) must not be what gets logged.
    body = b'{"for_date": "2022-04-01", "info": [{"name": "Lviv", "estimated_no_people": ' + (
        b"9" * 5000 + b"}]}"
    )

    with pytest.raises(ValueError, match="not UTF-8 JSON") as error:
        tourist.parse_tourist_file(KEY, body)

    assert "4300" not in str(error.value)
