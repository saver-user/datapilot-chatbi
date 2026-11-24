"""测试 eval/run_eval.py 的结果比较规则：严格口径与宽松口径（允许多列、日期/数值归一化，但不放过错误答案）。"""

from __future__ import annotations

import sys
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "eval"))

from run_eval import compare_to_references, load_eval_set, results_match  # noqa: E402


def test_extra_columns_are_allowed() -> None:
    expected = [(Decimal("145138.60"),)]
    actual = [("华东", Decimal("145138.60"))]
    assert results_match(expected, actual)
    assert compare_to_references([expected], actual) == (False, True)


def test_columns_matched_by_values_not_position() -> None:
    expected = [("华东", 10), ("华南", 20)]
    actual = [(20, "华南", 2), (10, "华东", 1)]
    assert results_match(expected, actual)


def test_row_alignment_is_checked_after_column_mapping() -> None:
    expected = [("华东", 10), ("华南", 20)]
    actual = [("华东", 20), ("华南", 10)]
    assert not results_match(expected, actual)


def test_missing_column_or_extra_row_fails() -> None:
    assert not results_match([("a", 1)], [("a",)])
    assert not results_match([("a", 1)], [("a", 1), ("b", 2)])
    assert not results_match([("a", 1)], [])


def test_each_expected_column_needs_its_own_actual_column() -> None:
    assert not results_match([(5, 5)], [(5,)])
    assert results_match([(5, 5)], [(5, 5, "x")])


def test_numeric_tolerance_accepts_rounding_but_not_wrong_values() -> None:
    assert results_match([(Decimal("456.10"),)], [(456.0977,)])
    assert results_match([(Decimal("0.7267"),)], [(0.72666,)])
    assert not results_match([(Decimal("0.0347"),)], [(0.036,)])
    assert not results_match([(96,)], [(97,)])


def test_dates_and_month_strings_are_normalized() -> None:
    month_ts = datetime(2026, 9, 1, tzinfo=timezone.utc)
    assert results_match([(month_ts, 10)], [(date(2026, 9, 1), 10)])
    assert results_match([(month_ts, 10)], [("2026-09", 10)])
    assert results_match([(date(2026, 10, 15), 3)], [("2026-10-15", 3)])
    assert not results_match([(date(2026, 10, 15), 3)], [("2026-10", 3)])


def test_type_mismatch_fails() -> None:
    assert not results_match([("10",)], [(10,)])


def test_empty_results() -> None:
    assert results_match([], [])
    assert compare_to_references([[]], []) == (True, True)


def test_any_reference_matches() -> None:
    long_form = [("华东", 1), ("华东", 2)]
    wide_form = [("华东", 1, 2)]
    assert compare_to_references([long_form, wide_form], [("华东", 1, 2)]) == (True, True)


def test_eval_set_loads_alternative_references() -> None:
    cases = {c.id: c for c in load_eval_set()}
    assert len(cases["q32"].reference_sqls) == 3
    assert cases["q2"].reference_sqls == [cases["q2"].expected_sql]
