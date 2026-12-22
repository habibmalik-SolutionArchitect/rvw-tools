"""Unit tests for rvw_tools.check: one rule per test, the reason in the name."""

import pytest

from rvw_tools.check import main, problems

GOOD = {
    "account_number": "40012345",
    "meter_serial": "RV23104567",
    "register_litres": "472345",
    "read_at": "2026-11-01T08:10:00Z",
}


def row(**changes: str) -> dict[str, str]:
    """A valid row with some fields changed."""
    return GOOD | changes


@pytest.fixture
def last() -> dict[str, int]:
    """The previous valid reading per meter: empty at the start of a file."""
    return {}


def test_a_good_row_has_no_problems(last):
    assert problems(row(), last) == []


@pytest.mark.parametrize(
    "field, value, expected",
    [
        ("account_number", "4001234", "not 8 digits starting with 4"),
        ("account_number", "50012345", "not 8 digits starting with 4"),
        ("meter_serial", "rv23104567", "not RV and 8 digits"),
        ("register_litres", "72000.5", "not a whole number"),
        ("register_litres", "100000000", "out of range"),
        ("read_at", "2026-11-01 08:10", "not UTC with Z"),
        ("read_at", "2099-01-01T00:00:00Z", "in the future"),
    ],
)
def test_each_rule_reports_its_problem(last, field, value, expected):
    found = problems(row(**{field: value}), last)
    assert len(found) == 1
    assert expected in found[0]


def test_a_lower_reading_on_the_same_meter_is_rejected(last):
    problems(row(), last)
    found = problems(row(register_litres="471000", read_at="2026-12-01T08:05:00Z"), last)
    assert found == ["register_litres 471000 is lower than the previous 472345"]


def test_a_replacement_meter_starts_again_near_zero(last):
    problems(row(), last)
    assert problems(row(meter_serial="RV26000009", register_litres="350"), last) == []


def test_an_invalid_row_does_not_become_the_previous_reading(last):
    problems(row(register_litres="900000", read_at="2099-01-01T00:00:00Z"), last)
    assert problems(row(register_litres="480000"), last) == []


def write_csv(path, *lines):
    path.write_text("account_number,meter_serial,register_litres,read_at\n" + "\n".join(lines) + "\n")
    return str(path)


def test_cli_exits_0_when_every_row_is_valid(tmp_path, capsys):
    f = write_csv(tmp_path / "ok.csv", "40012345,RV23104567,472345,2026-11-01T08:10:00Z")
    assert main([f]) == 0
    assert capsys.readouterr().out == "all 1 rows valid\n"


def test_cli_exits_1_and_names_the_line_when_a_row_is_invalid(tmp_path, capsys):
    f = write_csv(
        tmp_path / "bad.csv",
        "40012345,RV23104567,472345,2026-11-01T08:10:00Z",
        "4001234,RV23104567,481345,2026-12-01T08:05:00Z",
    )
    assert main([f]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "line 3: account_number '4001234' is not 8 digits starting with 4",
        "1 of 2 rows invalid",
    ]


def test_cli_exits_2_when_the_file_is_missing(tmp_path):
    assert main([str(tmp_path / "missing.csv")]) == 2
