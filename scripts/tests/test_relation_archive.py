"""The archive reader's CI tests use tiny synthetic data only."""

from hashlib import sha256
import json
from pathlib import Path
import zipfile

import pytest


@pytest.fixture
def reader(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for part in ("services/grader/src", "packages/processor-policy/src", "scripts"):
        monkeypatch.syspath_prepend(str(root / part))
    import relation_archive

    return relation_archive


def test_pin_is_external_and_checked_before_opening_archives(reader, tmp_path):
    raw = reader.RECEIPT.read_bytes().replace(b"\r\n", b"\n")
    assert sha256(raw).hexdigest() == reader.RECEIPT_SHA256
    changed = tmp_path / "changed.zip"
    changed.write_bytes(b"not the original")
    with pytest.raises(ValueError, match="digest"):
        reader.load_history(changed, tmp_path / "missing.zip")


@pytest.fixture
def sample(reader):
    row = dict(
        index=9,
        question="How many?",
        official_points=[{"subject": "A"}],
        material="A carried two boxes.",
        answer="Two boxes.",
    )
    captures = [
        dict(
            status="ok",
            text=reader.document(row, field),
            events=[[who, "two", "count", "box", "", "2"]],
        )
        for field, who in (("answer", ""), ("material", "A"))
    ]
    cases = [(row, {"index": 9})]
    previous = [dict(index=9, decisions=[dict(previous="unresolved")])]
    paired = [dict(index=9, decisions=[dict(state="same")])]
    return cases, captures, previous, paired


@pytest.mark.parametrize("change", ["status", "duplicate", "slot", "id", "missing"])
def test_history_rejects_incomplete_or_misaligned_rows(reader, sample, change):
    cases, captures, previous, paired = sample
    if change == "status":
        captures[0]["status"] = "failed"
    elif change == "duplicate":
        captures.append(captures[0])
    elif change == "slot":
        previous[0]["decisions"].append({})
    elif change == "id":
        paired[0]["index"] += 1
    else:
        captures.pop()
    with pytest.raises(ValueError):
        reader._history(cases, captures, previous, paired)


def test_read_only_replay_verifies_pairs_and_keeps_sides_separate(
    reader, sample, monkeypatch, tmp_path
):
    cases, captures, previous, paired = sample
    archive, events = tmp_path / "v8.zip", tmp_path / "v11.zip"
    archive.write_bytes(b"test baseline")

    def digest(data):
        return sha256(data).hexdigest()

    files = {
        "manifest.json": dict(v8_sha256=digest(archive.read_bytes())),
        "pairs.json": dict(rows=captures),
        "results/qwen-history.jsonl": previous[0],
        "results/paired-history.jsonl": paired[0],
    }
    pins = {}
    with zipfile.ZipFile(events, "x") as z:
        for key, content in files.items():
            raw = json.dumps(content).encode()
            z.writestr(key, raw)
            pins[key] = digest(raw)
    receipt = dict(
        archive=dict(
            sha256=digest(events.read_bytes()),
            v8_sha256=digest(archive.read_bytes()),
            manifest_sha256=pins["manifest.json"],
        ),
        study=dict(
            sources=dict(pairs=pins["pairs.json"], trf="test"),
            historical=dict(qwen=dict(answers=1)),
            files={k[8:]: v for k, v in pins.items() if k.startswith("results/")},
            paired={},
        ),
    )
    path = tmp_path / "test.json"
    path.write_bytes(json.dumps(receipt).encode())
    monkeypatch.setattr(reader, "RECEIPT", path)
    monkeypatch.setattr(reader, "RECEIPT_SHA256", digest(path.read_bytes()))
    monkeypatch.setattr(reader.event_inputs, "collect", lambda *_: ([], cases))
    monkeypatch.setattr(reader.multifact_inputs, "records", lambda *_: cases)
    monkeypatch.setattr(reader.multifact_inputs, "inputs", lambda *_: [])
    monkeypatch.setattr(reader.capture_multifact_syntax, "load", lambda *_: {})
    monkeypatch.setattr(reader.event_pairs, "measure", lambda *_: ({}, paired))
    _, [(row, baseline, left, right, before, after)] = reader.load_history(
        archive, events
    )
    assert (row, baseline) == cases[0]
    assert (left, right) == (captures[1]["events"], captures[0]["events"])
    assert (before, after) == (previous[0]["decisions"], paired[0]["decisions"])
    assert set(tmp_path.iterdir()) == {archive, events, path}
    monkeypatch.setattr(reader.event_pairs, "measure", lambda *_: ({}, []))
    with pytest.raises(ValueError, match="did not reproduce"):
        reader.load_history(archive, events)
    events.write_bytes(events.read_bytes() + b"changed")
    with pytest.raises(ValueError, match="digest"):
        reader.load_history(archive, events)
