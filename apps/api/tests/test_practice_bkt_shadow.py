"""Unit tests and a reproducible, entirely synthetic pyBKT smoke run."""

import json
from dataclasses import replace
from datetime import timedelta
from importlib.metadata import PackageNotFoundError
from uuid import UUID, uuid4

import pytest
from test_practice_events import DAY, NOW, SCOPE, fact

from edu_grader_api.services import practice_bkt_shadow as shadow
from edu_grader_api.services.practice_follow_up import RETEST_DELAY, Work

START = NOW - 40 * DAY


def _work(opened, ratio, *, fresh=True, assignment=None, position=1, **changes):
    first = fact(
        submitted_at=opened + timedelta(minutes=1),
        reviewed_at=opened + timedelta(minutes=2),
        published_at=opened + timedelta(minutes=3),
        score_ratio=ratio,
        **changes,
    )
    return Work(assignment or uuid4(), opened, first, first, fresh, position)


def _evaluate(rows):
    return shadow._evaluate(rows, as_of=NOW, **SCOPE)


def _example():
    source = _work(START, 0.5)
    new = _work(START + DAY, 1.0)
    early = _work(START + 4 * DAY, 1.0)
    missed = _work(new.feedback_at + RETEST_DELAY, 0.0)
    retry = _work(missed.feedback_at + DAY, 1.0)
    passed = _work(retry.feedback_at + RETEST_DELAY, 1.0)
    return source, new, early, missed, retry, passed


def _repeat_source():
    original = _work(START, 1.0)
    repeat = _work(
        START + DAY, 0.0, fresh=False, question_version_id=original.first.question_version_id
    )
    new = _work(START + 2 * DAY, 1.0)
    retest = _work(new.feedback_at + RETEST_DELAY, 1.0)
    return original, repeat, new, retest


def _mixed_paper(first_id, second_id):
    first = _work(START, 1.0, assignment_item_id=UUID(int=first_id))
    second = _work(
        START,
        0.0,
        assignment=first.assignment_id,
        position=2,
        assignment_item_id=UUID(int=second_id),
    )
    return first, second, _work(START + DAY, 1.0)


def test_real_engine_predicts_correctness_and_scores_only_paired_v3_examples():
    pytest.importorskip("pyBKT")
    predict = shadow._load_predictor()
    # Emission probability includes guessing and slipping, distinct from latent mastery.
    assert predict(()) == pytest.approx(0.34)
    assert predict((True,)) == pytest.approx(0.62)
    assert predict((False,)) == pytest.approx(0.323030303)
    assert predict((True, False)) < predict((False, True))
    rows = _example()
    report = _evaluate(rows)
    assert report["version"] == "practice-bkt-shadow-v3"
    assert report["engine"] == "pyBKT==1.5.0"
    assert report["next_fresh"]["count"] == 5
    assert report["next_fresh"]["paired_count"] == 3
    assert report["after_miss"]["count"] == report["after_miss"]["full_count"] == 2
    assert report["retest_14d"]["paired_count"] == report["retest_14d"]["count"] == 2
    assert report["retest_14d"]["full_count"] == 1
    delayed = report["retest_14d"]
    expected = (predict((False, True, True)) + predict((False, True, True, False, True)) - 1) / 2
    assert delayed["mean_error"]["bkt"] == pytest.approx(expected)
    assert delayed["paired_mean_error"]["bkt"] == pytest.approx(expected)
    assert delayed["paired_mean_error"]["frequency"] == pytest.approx((3 / 5 + 4 / 7 - 1) / 2)
    assert report == _evaluate([*reversed(rows), *rows])
    assert not any(str(value) in json.dumps(report) for value in SCOPE.values())


def test_real_engine_uses_position_for_mixed_papers_and_only_fresh_predictors():
    pytest.importorskip("pyBKT")
    predict = shadow._load_predictor()
    report = _evaluate(_mixed_paper(1, 2))
    assert report == _evaluate(reversed(_mixed_paper(4, 3)))
    assert report["next_fresh"]["bkt_brier"] == pytest.approx((1 - predict((True, False))) ** 2)
    repeat = _evaluate(_repeat_source())
    assert repeat["retest_14d"]["bkt_brier"] == pytest.approx((1 - predict((True, True))) ** 2)


@pytest.fixture
def prefixes(monkeypatch):
    observed = []

    def predict(prefix):
        observed.append(prefix)
        return 0.25

    monkeypatch.setattr(shadow, "_load_predictor", lambda: predict)
    return observed


def test_repeated_miss_starts_a_cycle_but_is_never_a_prediction_or_input(prefixes):
    original, repeat, new, retest = _repeat_source()
    report = _evaluate([new, repeat, original, repeat, retest])
    assert prefixes == [(True,), (True, True)]
    assert report["next_fresh"]["count"] == 2
    assert report["after_miss"]["count"] == report["retest_14d"]["count"] == 1
    assert report["retest_14d"]["paired_count"] == 0
    assert report["retest_14d"]["frequency_brier"] == (1 - 3 / 4) ** 2
    simultaneous = _work(repeat.feedback_at, 1.0)
    assert _evaluate([original, repeat, simultaneous])["after_miss"]["count"] == 0
    with pytest.raises(ValueError, match="Mismatched practice scope"):
        _evaluate([original, _work(START, 0.0, fresh=False, tenant_id=uuid4())])


def test_same_paper_prefix_is_independent_of_random_ids_and_delivery_order(prefixes):
    assert _evaluate(_mixed_paper(1, 2)) == _evaluate(reversed(_mixed_paper(4, 3)))
    assert prefixes == [(True, False), (True, False)]


def test_only_earlier_feedback_enters_a_prediction_even_on_overlapping_papers(prefixes):
    source = _work(START, 0.5)
    corrected = source.first.model_copy(
        update={
            "attempt_number": 2,
            "event_type": "correction_published",
            "publication_id": uuid4(),
            "attempt_answer_id": uuid4(),
            "decision_id": uuid4(),
            "submitted_at": START + DAY,
            "reviewed_at": START + DAY,
            "published_at": START + DAY,
            "score_ratio": 1.0,
        }
    )
    source = replace(source, current=corrected)
    overlap = _work(source.feedback_at, 1.0)
    first = _work(START + 2 * DAY, 0.0)
    second = _work(first.opened_at, 1.0, assignment=first.assignment_id, position=2)
    summary = _evaluate([source, overlap, first, second])["next_fresh"]
    assert prefixes == [(False, True), (False, True)]
    assert summary["count"] == 2 and summary["paired_count"] == 0
    assert summary["bkt_brier"] == (0.25**2 + 0.75**2) / 2
    assert summary["paired_bkt_brier"] is None and summary["paired_v3_brier"] is None


def test_retest_is_classified_at_opening_and_not_selected_by_later_result(prefixes):
    source, new, *_ = _example()
    due = new.feedback_at + RETEST_DELAY
    early = _work(due - timedelta(microseconds=1), 1.0)
    on_time = _work(due, 0.5)
    same_paper = _work(due, 1.0, assignment=on_time.assignment_id, position=2)
    report = _evaluate([source, new, early, on_time, same_paper])
    assert report["retest_14d"]["count"] == 2 and report["retest_14d"]["full_count"] == 1
    assert prefixes == [(False,), (False, True), (False, True), (False, True)]


def test_calibration_respects_pairing_and_nulls_and_keeps_the_sign(prefixes):
    # Only the last prediction has three earlier observations and a v3 estimate.
    rows = [_work(START + i * DAY, ratio) for i, ratio in enumerate((1.0, 1.0, 1.0, 0.0))]
    report = _evaluate(rows)
    summary = report["next_fresh"]
    assert summary["count"] == 3 and summary["paired_count"] == 1
    assert summary["mean_error"]["bkt"] == pytest.approx(0.25 - 2 / 3)
    assert summary["paired_mean_error"]["bkt"] == 0.25
    assert summary["paired_mean_error"]["frequency"] == 4 / 5
    assert summary["paired_frequency_brier"] == (4 / 5) ** 2
    assert summary["paired_mean_error"]["v3"] ** 2 == summary["paired_v3_brier"]
    empty = report["retest_14d"]
    assert all(value is None for value in empty["mean_error"].values())
    assert all(value is None for value in empty["paired_mean_error"].values())
    assert empty["paired_frequency_brier"] is None


def test_scopes_and_freshness_and_cutoff_are_respected(prefixes):
    source, new, *_ = _example()
    ignored = [
        _work(START + 2 * DAY, 0.0, fresh=False),
        _work(START + 2 * DAY, 0.0, class_id=uuid4()),
        _work(START + 2 * DAY, 0.0, subject="mathematics"),
        _work(START + 2 * DAY, 0.0, objective_revision_id=uuid4()),
        _work(NOW, 1.0),
    ]
    assert _evaluate([source, *ignored])["next_fresh"]["count"] == 0
    assert _evaluate([source, new, *ignored])["next_fresh"]["count"] == 1
    assert prefixes == [(False,)]
    with pytest.raises(ValueError, match="Mismatched practice scope"):
        _evaluate([source, new, _work(START, 1.0, student_id=uuid4())])
    conflict = replace(source, first=source.first.model_copy(update={"score_ratio": 1.0}))
    with pytest.raises(ValueError, match="Conflicting practice event"):
        _evaluate([source, conflict])


def test_unavailable_engine_never_fabricates_a_comparison(monkeypatch):
    def missing(_name):
        raise PackageNotFoundError

    monkeypatch.setattr(shadow, "version", missing)
    assert _evaluate([])["engine"] is None
    with pytest.raises(RuntimeError, match="bkt-shadow"):
        _evaluate(_example())
    monkeypatch.setattr(shadow, "version", lambda _name: "0.0.1")
    with pytest.raises(RuntimeError, match="Expected pyBKT"):
        _evaluate(_example())


if __name__ == "__main__":
    mixed = _evaluate(_mixed_paper(1, 2))
    repeat = _evaluate(_repeat_source())
    demo = {
        "synthetic": True,
        **_evaluate(_example()),
        "separate_regressions": {
            "repeat_source_retest": repeat["retest_14d"],
            "mixed_paper_next_fresh": mixed["next_fresh"],
            "same_after_rekey": mixed == _evaluate(reversed(_mixed_paper(4, 3))),
        },
    }
    print(json.dumps(demo, indent=2, allow_nan=False))
