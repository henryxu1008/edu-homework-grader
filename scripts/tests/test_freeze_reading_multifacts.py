"""Small synthetic controls for the offline development cohort."""

from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
import zipfile

import pytest


@pytest.fixture
def tool(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in (
        "apps/api/src",
        "services/grader/src",
        "packages/processor-policy/src",
        "scripts",
    ):
        monkeypatch.syspath_prepend(str(root / folder))
    import freeze_reading_multifacts

    return freeze_reading_multifacts


def _row(**changes):
    return {
        "index": 3,
        "id": "B07",
        "kind": "standard",
        "answer": "private student answer",
        "material": "private original material",
        "expected": [0, 1],
        "official": [0, 1],
        "official_hybrid": [],
        "required_lines": [[1, 3], [2, 3]],
        "official_lines": [[1], [3, 2]],
    } | changes


def test_keeps_point_identity_across_partial_recovery(tool):
    reasons = ["verified/subject", "insufficient/claim"]
    row = tool._point_row(_row(), "key", [0], reasons)
    assert row["original_blocked"] == {"0": reasons[0], "1": reasons[1]}
    assert row["blocked"] == {"1": reasons[1]}
    assert row["complete"] == [1]
    assert tool._cohort([row]) == {
        "original_points": 2,
        "points": 1,
        "questions": 1,
        "answers": 1,
        "dual_points": 1,
        "complete_points": 1,
        "reasons": {reasons[1]: 1},
    }
    assert b"private" not in tool._encode(row)


@pytest.mark.parametrize(
    "changes",
    [
        {"official": []},
        {"expected": [], "kind": "swapped"},
        {"official_hybrid": [0, 1]},
    ],
)
def test_excludes_unrelated_misses_and_keeps_controls(tool, changes):
    row = tool._point_row(_row(**changes), "key", [], ["insufficient/owner"] * 2)
    assert not row["blocked"] and not row["original_blocked"]


def test_fails_on_missing_or_out_of_range_point_identity(tool):
    with pytest.raises(ValueError):
        tool._point_row(_row(), "key", [], ["insufficient/claim"])
    with pytest.raises(ValueError, match="Unpaired"):
        tool._point_row(_row(expected=[2], official=[2]), "key", [], ["a", "b"])


@pytest.mark.parametrize(
    "change",
    [
        {},
        {"index": 1},
        {"id": "other"},
        {"expected": [0]},
        {"official_state": "timeout"},
    ],
)
def test_verified_replay_binds_index_label_and_cached_outcome(
    tool, tmp_path, monkeypatch, change
):
    audit = tool.audit
    row = _row(index=0, official_state="ok") | change
    raw = tool._encode({"input_sha256": audit.STRUCTURED_SEALED, "rows": [row]})
    receipt = json.loads(audit.RECEIPT.read_bytes())
    receipt["answers"] = 1
    receipt["versions"]["v8"]["summary_sha256"] = sha256(raw).hexdigest()
    archive = tmp_path / "case.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("summary14.json", raw)
        z.writestr(
            "output/official/000.json", tool._encode({"key": "abc", "state": "ok"})
        )
    items = [{"id": "B07", "responses": [{"kind": "standard", "score": 1}]}]
    request = SimpleNamespace(text=row["answer"])
    old = SimpleNamespace(points=[None, None])
    monkeypatch.setattr(
        audit, "read_inputs", lambda *a: (audit.STRUCTURED_SEALED, items, {})
    )
    monkeypatch.setattr(audit, "build_cases", lambda *a: [(request, old)])
    monkeypatch.setattr(audit, "content_for", lambda *a: "saved content")

    def replay(entry, req, baseline, content, model, digest):
        assert not change
        assert req is request and baseline is old and entry["key"] == "abc"
        assert content == "saved content" and model == audit.MODEL and digest is None
        return SimpleNamespace(
            points=[SimpleNamespace(risks=[]), SimpleNamespace(risks=["ownership"])]
        ), ["verified/subject", "insufficient/claim"]

    monkeypatch.setattr(audit, "replay", replay)
    with zipfile.ZipFile(archive) as z:
        if change:
            with pytest.raises(ValueError, match="Unpaired"):
                tool._replay(z, receipt)
        else:
            (result,) = tool._replay(z, receipt)
            assert result["before"] == [0] and result["blocked"] == {
                "1": "insufficient/claim"
            }


@pytest.fixture
def bundle(tool, monkeypatch, tmp_path):
    archive = tmp_path / "v8.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("synthetic", "")
    receipt = json.loads(tool.audit.RECEIPT.read_bytes())
    receipt["versions"]["v8"]["archive_sha256"] = sha256(
        archive.read_bytes()
    ).hexdigest()
    path = tmp_path / "receipt.json"
    path.write_bytes(tool._encode(receipt))
    monkeypatch.setattr(tool.audit, "RECEIPT", path)
    calls = []
    monkeypatch.setattr(
        tool.audit, "verify_frozen", lambda *args: calls.append("frozen")
    )
    reasons = ["insufficient/claim"] * 2
    rows = [
        tool._point_row(_row(id="A02", index=1), "a", [0, 1], reasons),
        tool._point_row(_row(kind="swapped", index=2, expected=[]), "b", [1], reasons),
        tool._point_row(_row(), "c", [], reasons),
    ]

    def replay(*args):
        calls.append("development")
        return rows

    monkeypatch.setattr(tool, "_replay", replay)
    manifest, _ = tool._bundle(rows, receipt)
    digest = sha256(tool._encode(manifest)).hexdigest()
    monkeypatch.setattr(tool, "BASELINE_MANIFEST_SHA256", digest)
    return archive, tmp_path / "out", calls, rows


def test_replay_preserves_controls_global_metrics_and_exclusive_writes(tool, bundle):
    archive, directory, calls, _ = bundle
    manifest = tool.freeze(archive, directory)
    assert calls == ["frozen", "development"]
    assert manifest["global"]["answers"] == 3
    assert manifest["global"]["exact"] == 1
    assert manifest["groups"]["B"]["zero_errors"] == 1
    assert manifest["groups"]["B"]["swapped_errors"] == 1
    assert manifest["cohort"]["points"] == 2
    loaded, rows = tool.load_baseline(directory)
    assert manifest == loaded
    assert [row["index"] for row in rows] == [2, 3]
    with pytest.raises(FileExistsError):
        tool.freeze(archive, directory)
    assert tool.load_baseline(directory) == (loaded, rows)
    assert calls == ["frozen", "development"]


@pytest.mark.parametrize("target", ["manifest.json", "baseline.jsonl"])
def test_rejects_modified_publication(tool, bundle, target):
    archive, directory, _, _ = bundle
    tool.freeze(archive, directory)
    with (directory / target).open("ab") as output:
        output.write(b" ")
    with pytest.raises(ValueError, match="manifest|digest"):
        tool.load_baseline(directory)


def test_changed_reference_cannot_move_the_baseline(tool, bundle):
    archive, directory, _, rows = bundle
    # Alter a diagnosis without changing totals.
    rows[-1]["original_blocked"]["0"] = "insufficient/role"
    with pytest.raises(ValueError, match="pinned v9"):
        tool.freeze(archive, directory)
    assert not directory.exists()


def test_archive_hash_failure_happens_before_any_code_runs(tool, bundle):
    archive, directory, calls, _ = bundle
    archive.write_bytes(b"changed")
    with pytest.raises(ValueError, match="Archive"):
        tool.freeze(archive, directory)
    assert not calls
    assert not directory.exists()
