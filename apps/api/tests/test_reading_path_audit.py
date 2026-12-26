"""Use tiny synthetic passages. Never open a sealed corpus in CI."""

from pathlib import Path

import pytest


@pytest.fixture
def paths(monkeypatch):
    root = Path(__file__).parents[3]
    monkeypatch.syspath_prepend(str(root / "services/grader/src"))
    monkeypatch.syspath_prepend(str(root / "scripts"))
    import audit_reading_paths

    return audit_reading_paths


def test_candidates_distinguish_unreachable_first_extra_and_forced(paths):
    r = paths.opportunities([1, 3], ["1+2", "1+3+4", "1+3"])
    assert r["reachable"] == r["exact_possible"] == 1
    assert r["first_complete"] == r["forced_complete"] == 0
    forced = paths.opportunities([1, 3], ["1+2+3", "1+3+4"])
    assert forced["forced_complete"] == forced["first_complete"] == 1
    assert not forced["exact_possible"]
    assert paths.opportunities([1, 3], ["2+3"])["reachable"] == 0
    empty = paths.opportunities([1, 3], [])
    assert empty["no_options"] and not empty["forced_complete"]


def test_missing_and_wrong_point_do_not_fill_another_citation(paths):
    row = dict(
        required_lines=[[1, 3], [2, 4]],
        official_lines=[[2, 4], [1, 3]],
        local_lines=[[], []],
        official_hybrid=[0],
        local_hybrid=[],
    )
    data = paths.point_audit(row, 0, ["1+3", "2+4"])
    assert data["official_accepted_incomplete"] == 1
    assert not data["official_complete"]
    assert data["local_missing"] == data["local_lost_from_first"] == 1
    assert data["official_missed_reachable"] == data["local_missed_reachable"] == 1


def test_retrieve_nonfirst_path_and_report_by_length(paths, monkeypatch):
    monkeypatch.setattr(
        paths, "content_for", lambda req, old: '{"points":[{"citation_options":["2","1+2+3"]}]}'
    )
    row = dict(
        id="B02",
        required_lines=[[1, 2, 3]],
        official_lines=[[1, 2, 3]],
        local_lines=[[2]],
        official_hybrid=[0],
        local_hybrid=[],
        expected=[0],
        kind="standard",
        official=[0],
        local=[],
    )
    data = paths.audit([row], [(None, None)])
    for key in ("B", "standard", "all", "3_lines", "B_3_lines"):
        assert data["paths"][key]["official_added_to_first"] == 1
        assert data["paths"][key]["local_missed_reachable"] == 1


def test_stops_are_counted_once_per_answer_and_separate_from_fallback(paths):
    rows = [
        dict(
            expected=[0, 1],
            kind="paraphrase",
            local=[0, 1],
            local_hybrid=[],
            local_points=[{"risks": ["quantity"]}, {"risks": ["quantity", "ownership"]}],
        ),
        dict(expected=[], kind="relation", local=[0], local_hybrid=[]),
        dict(expected=[], kind="relation", local=None, local_hybrid=[]),
    ]
    data = paths.safeguards(rows, "local")
    assert data["paraphrase_risks_by_answer"] == {"quantity": 1, "ownership": 1}
    assert data["paraphrase_blocked"] == data["correct_to_wrong"] == 1
    assert data["zero_protected"] == data["wrong_to_correct"] == 1
    assert data["fallback_correct"] == 1
