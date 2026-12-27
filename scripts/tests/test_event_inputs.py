"""Verify text-only event input selection without opening the historical archive."""

from hashlib import sha256
import json
from pathlib import Path
import sys

import pytest


@pytest.fixture
def tool(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import event_inputs

    return event_inputs


def test_event_annotations_are_pinned_across_platforms(tool, tmp_path, monkeypatch):
    rows = tool.freeze()
    assert len(rows) == len({r["text"] for r in rows}) == 30
    assert sum(len(r["events"]) for r in rows) == 31
    assert sum(len(r["links"]) for r in rows) == 10
    assert sum(r["kind"] == "ambiguous" and not r["links"] for r in rows) == 4
    assert sum(not r["events"] and not r["links"] for r in rows) == 3
    path = tmp_path / "windows.json"
    raw = tool.FIXTURE.read_bytes().replace(b"\r\n", b"\n")
    path.write_bytes(raw.replace(b"\n", b"\r\n"))
    monkeypatch.setattr(tool, "FIXTURE", path)
    assert tool.freeze() == rows
    path.write_bytes(raw + b" ")
    with pytest.raises(ValueError, match="annotations"):
        tool.freeze()


@pytest.mark.parametrize("mutation", ["identity", "missing", "arity", "reversed"])
def test_invalid_repin_is_rejected(tool, tmp_path, monkeypatch, mutation):
    rows = tool.freeze()
    if mutation == "identity":
        rows[0]["id"] = rows[1]["id"]
    elif mutation == "missing":
        rows[0]["events"][0][0] = "Absent"
    elif mutation == "arity":
        rows[0]["events"][0].pop()
    else:
        next(r for r in rows if r["links"])["links"][0].reverse()
    raw = json.dumps(rows).encode()
    path = tmp_path / "bad.json"
    path.write_bytes(raw)
    monkeypatch.setattr(tool, "FIXTURE", path)
    monkeypatch.setattr(tool, "FIXTURE_SHA256", sha256(raw).hexdigest())
    with pytest.raises(ValueError):
        tool.freeze()


@pytest.fixture
def projected(tool, monkeypatch):
    first = (
        dict(answer="Zoë read.", question="secret"),
        dict(blocked={"1": "risk"}, kind="standard"),
    )
    control = (dict(answer="Lee ran."), dict(blocked={}, kind="swapped"))
    duplicate = (dict(answer="Zoë read."), dict(blocked={"0": "held"}, kind="swapped"))
    excluded = (dict(answer="Excluded."), dict(blocked={}, kind="standard"))
    rows = [first, control, duplicate, excluded]
    monkeypatch.setattr(tool.multifact_inputs, "records", lambda a, b: rows)
    monkeypatch.setattr(
        tool, "freeze", lambda: [dict(text="Tula ran.", links=["secret"])]
    )
    monkeypatch.setattr(
        tool.multifact_inputs,
        "contrasts",
        lambda: [dict(answers=[dict(text="Mo flew.", states=["secret"])])],
    )
    expected = sorted(
        ["Zoë read.", "Lee ran.", "Mo flew.", "Tula ran."],
        key=lambda s: sha256(s.encode()).digest(),
    )
    raw = json.dumps(expected, ensure_ascii=False).encode()
    monkeypatch.setattr(tool, "INPUT_SHA256", sha256(raw).hexdigest())
    return rows, expected, raw


def test_only_deduplicated_text_is_published(tool, projected, tmp_path, monkeypatch):
    rows, expected, raw = projected
    texts, pairs = tool.collect(Path("archive"), Path("baseline"))
    assert texts == expected
    assert pairs == rows[:3]
    rows.reverse()
    assert tool.collect(Path("archive"), Path("baseline"))[0] == expected
    path = tmp_path / "bundle.json"
    monkeypatch.setattr(sys, "argv", ["tool", "archive", "baseline", str(path)])
    tool.main()
    assert path.read_bytes() == raw
    with pytest.raises(FileExistsError):
        tool.main()
    assert path.read_bytes() == raw


def test_changed_order_or_selection_fails_before_write(
    tool, projected, tmp_path, monkeypatch
):
    rows, expected, _ = projected
    with pytest.raises(ValueError, match="bundle"):
        tool.encode(expected[::-1])
    rows[3][1]["kind"] = "swapped"
    path = tmp_path / "bundle.json"
    monkeypatch.setattr(sys, "argv", ["tool", "archive", "baseline", str(path)])
    with pytest.raises(ValueError, match="bundle"):
        tool.main()
    assert not path.exists()
