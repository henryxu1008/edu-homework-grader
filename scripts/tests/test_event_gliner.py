"""Parser-free checks of the offline structured extraction boundary."""

import json
from pathlib import Path

import pytest


@pytest.fixture
def adapter(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import capture_event_gliner

    return capture_event_gliner


def test_projection_uses_field_names_and_retains_incomplete_evidence(adapter):
    text = "Néa filed 5 plans."
    instance = {
        "other": None,
        "item": dict(start=12, end=17, text="plans"),
        "amount": dict(start=10, end=11, text="5"),
        "actor": dict(start=0, end=3, text="Néa"),
        "action": dict(start=4, end=9, text="filed"),
    }
    raw = {adapter.LABEL: [instance, instance | {"amount": None}]}
    (row,) = adapter.records([text], [raw])
    assert row["events"] == [["Néa", "filed", "5", "plans", ""]]
    assert row["links"] == []
    assert len(row["raw"][adapter.LABEL]) == 2
    with pytest.raises(ValueError):
        adapter.records([text, "Extra"], [raw])


@pytest.mark.parametrize(
    "value",
    [
        "4",
        {"text": "4"},
        {"start": True, "end": 2, "text": "4"},
        {"start": 1, "end": 3, "text": "4"},
        {"start": 1, "end": 2, "text": "9"},
    ],
)
def test_refuse_unbound_source_spans(adapter, value):
    with pytest.raises(ValueError):
        adapter._surface(" 4", value)


@pytest.mark.parametrize(
    "data", [[], ["x", "x"], ["   "], [{"text": "x", "labels": []}]]
)
def test_only_unlabelled_text_before_model_loading(adapter, tmp_path, data):
    source = tmp_path / "texts.json"
    source.write_text(json.dumps(data), encoding="utf-8")
    target = tmp_path / "private.json"
    with pytest.raises(ValueError, match="unique"):
        adapter.capture(source, target, tmp_path)
    assert not target.exists()
    target.write_bytes(b"previous version")
    with pytest.raises(FileExistsError):
        adapter.capture(source, target, tmp_path)
    assert target.read_bytes() == b"previous version"
