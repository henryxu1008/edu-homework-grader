"""Synthetic identity matrices. No models, evaluation data or live grader."""

import sys

import pytest

from edu_grader.reading_assignment import Assignment, assign


@pytest.fixture
def solve():
    pytest.importorskip("scipy.optimize")
    return assign


def test_missing_solver_is_explicit_and_never_falls_back_to_greedy(monkeypatch):
    monkeypatch.setitem(sys.modules, "scipy.optimize", None)
    with pytest.raises(ImportError, match="requires scipy"):
        assign([[1]])


def test_global_optimum_is_independent_of_answer_and_question_order(solve):
    # A row-wise greedy match of row 0 to column 0 would strand row 1.
    scores = [[0.95, 0.85], [0.9, None]]
    assert solve(scores) == (Assignment("matched", 1), Assignment("matched", 0))
    assert solve(scores[::-1]) == (Assignment("matched", 0), Assignment("matched", 1))
    assert solve([row[::-1] for row in scores]) == (
        Assignment("matched", 0),
        Assignment("matched", 1),
    )
    assert scores == [[0.95, 0.85], [0.9, None]]


def test_empty_partial_and_unrelated_answers_can_abstain(solve):
    assert solve([]) == ()
    assert solve([[], []]) == (Assignment("unmatched"),) * 2
    assert solve([[None, 0, -0.2], [0, -1, None]]) == (Assignment("unmatched"),) * 2
    assert solve([[0.7], [0.2], [None]]) == (
        Assignment("matched", 0),
        Assignment("unmatched"),
        Assignment("unmatched"),
    )
    assert solve([[None, 0.6, 0.1]]) == (Assignment("matched", 1),)


def test_equal_global_totals_affect_only_rows_with_different_partners(solve):
    # No local tie, but two assignments score 1.5 + 1.0 overall.
    scores = [[0.9, 0.8, None], [0.7, 0.6, None], [None, None, 1]]
    assert solve(scores) == (
        Assignment("ambiguous"),
        Assignment("ambiguous"),
        Assignment("matched", 2),
    )


def test_a_local_tie_can_be_disambiguated_by_another_point(solve):
    assert solve([[0.8, 0.8], [None, 0.9]]) == (
        Assignment("matched", 0),
        Assignment("matched", 1),
    )


def test_a_single_fact_cannot_support_two_competing_points(solve):
    assert solve([[1], [1]]) == (Assignment("ambiguous"),) * 2
    assert solve([[1], [0.98]], margin=0.02) == (Assignment("ambiguous"),) * 2
    assert solve([[1], [0.98]], margin=0.01) == (
        Assignment("matched", 0),
        Assignment("unmatched"),
    )


def test_margin_applies_to_the_total_including_an_unmatched_option(solve):
    assert solve([[0.05, None]], margin=0.05) == (Assignment("ambiguous"),)
    scores = [[0.8, 0.6], [0.7, 0.51]]
    assert solve(scores, margin=0.01) == (Assignment("ambiguous"),) * 2
    assert solve(scores, margin=0.009) == (
        Assignment("matched", 0),
        Assignment("matched", 1),
    )


def test_large_tied_component_and_independent_rows(solve):
    rows = [[1] * 32 + [None] for _ in range(32)]
    rows.extend([[None] * 32 + [1], [None] * 33])
    assert solve(rows) == (Assignment("ambiguous"),) * 32 + (
        Assignment("matched", 32),
        Assignment("unmatched"),
    )


@pytest.mark.parametrize("margin", [-1, float("nan"), float("inf"), True])
def test_invalid_margin_rejected_even_without_points(margin):
    with pytest.raises(ValueError, match="margin"):
        assign([], margin=margin)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf"), True, "1"])
def test_invalid_scores_never_become_candidates(solve, value):
    with pytest.raises(ValueError, match="finite"):
        solve([[1], [value]])


def test_inconsistent_column_count_rejected():
    with pytest.raises(ValueError, match="rectangular"):
        assign([[], [1]])
