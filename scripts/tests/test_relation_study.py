"""Public development evidence must be replayable offline on a clean checkout."""

from pathlib import Path

import pytest


@pytest.fixture
def study(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in (
        "services/grader/src",
        "packages/processor-policy/src",
        "scripts",
        "apps/api/src",
        "services/generator/src",
    ):
        monkeypatch.syspath_prepend(str(root / folder))
    import diagnose_relations

    return diagnose_relations


def test_fixed_controls_and_semantic_ablation(study):
    metrics, traces = study.synthetic()
    assert {k: (s["exact"], s["total"]) for k, s in metrics.items()} == {
        "relations": (25, 25),
        "verbnet": (24, 26),
        "combined": (26, 26),
        "end_to_end": (12, 12),
    }
    for suite, rows in traces.items():
        assert len({r["id"] for r in rows}) == len(rows)
        assert not any(
            metrics[suite][k] for k in ("false_support", "false_conflict", "wrong_path")
        )
    for row in traces["end_to_end"]:
        decision = row["decision"]
        if decision["state"] in ("supported", "conflict"):
            assert decision["witnesses"] == ["supported", "supported"]
            assert decision["question"]["subject"]
            assert len(decision["source"]["path"]) == 3
            assert len(decision["answer"]["path"]) == 1
        if decision.get("witnesses") == ["conflict", "conflict"]:
            assert decision["state"] == "insufficient"


def test_witness_survives_line_reordering_but_not_omission(study):
    from capture_multifact_syntax import load

    cases = study._public("reading_relations_v1.json")["passages"]
    roles = study._public("reading_relation_lexicon_v1.json")["roles"]
    file = "reading_relations_syntax_v1.json"
    texts = sorted({t for p in cases for t in p["lines"]})
    syntax = load(study.FIXTURES / file, texts, study.PUBLIC[file])
    for p in cases:
        if p["state"] != "linked":
            continue
        docs = [study.Document(t, syntax[t], roles) for t in p["lines"]]
        reverse = study.link(docs[::-1], p["owner"], p["anchor"])
        assert [e.line for e in reverse.path] == [len(docs) - 1 - i for i in p["path"]]
        for index in p["path"]:
            assert (
                study.link(docs[:index] + docs[index + 1 :], p["owner"], p["anchor"])
                is None
            )
        assert study.link(docs, p["rival"], p["anchor"]) is None


def test_changed_public_data_is_rejected(study, tmp_path, monkeypatch):
    name = "reading_relations_v1.json"
    monkeypatch.setattr(study, "FIXTURES", tmp_path)
    (tmp_path / name).write_bytes(b"{}")
    with pytest.raises(ValueError, match="Changed synthetic"):
        study.synthetic()


def test_corpus_digests_checked_before_nltk_import(study, tmp_path):
    from relation_frames import build, enrich

    wrong = tmp_path / "incomplete.zip"
    wrong.write_bytes(b"")
    with pytest.raises(ValueError, match="verbnet3"):
        build(wrong)
    with pytest.raises(ValueError, match="WordNet"):
        enrich({}, wrong)


def test_legacy_unverified_roles_never_default_to_counts(study):
    from relation_proof import _gap

    for kind in ("rate", "identifier", "count", "delta", "ratio"):
        observed = ["Sam", "two", kind, "", "", "2"]
        assert _gap("Sam", observed, observed) == "unbound_" + kind
        assert _gap("", observed, observed) == "missing_owner"
        assert (
            _gap("Sam", observed, ["Sam", "two", "measure", "kg", "", "2"])
            == "operation_disagreement"
        )
