"""Read-only development replay of frozen v8 answers and v11 extraction evidence."""

from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import zipfile

from capture_event_pairs import document
import capture_multifact_syntax
import event_inputs
import event_pairs
import multifact_inputs

RECEIPT = Path(__file__).resolve().parents[1] / "docs/examples/reading-events-v1.json"
RECEIPT_SHA256 = "7d9cdb828b240569573e657bb13d57c5995a439af74a6de3d0ddc61a9e78546b"

History = tuple[dict, dict, list[list[str]], list[list[str]], list[dict], list[dict]]


def _verified(raw: bytes, digest: str) -> bytes:
    if sha256(raw).hexdigest() != digest:
        raise ValueError("Frozen reading evidence digest mismatch")
    return raw


def _history(cases, captures, previous, paired) -> list[History]:
    by_text = {}
    for entry in captures:
        if entry["status"] != "ok" or entry["text"] in by_text:
            raise ValueError("Incomplete or duplicate v11 capture")
        by_text[entry["text"]] = entry["events"]

    seen = set()
    history = []
    for (row, baseline), prior, pair in zip(cases, previous, paired, strict=True):
        index = row["index"]
        if (
            index in seen
            or not index == baseline["index"] == prior["index"] == pair["index"]
        ):
            raise ValueError("Mismatched or duplicate history identity")
        seen.add(index)
        left = by_text.get(document(row, "material"))
        right = by_text.get(document(row, "answer"))
        before, after = prior["decisions"], pair["decisions"]
        if any(
            not values or len(values) != len(row["official_points"])
            for values in (left, right, before, after)
        ):
            raise ValueError("Incomplete v11 scoring point alignment")
        # A source capture is shared by multiple answers. Isolate downstream edits.
        history.append(
            (
                row,
                baseline,
                [e.copy() for e in left],
                [e.copy() for e in right],
                before,
                after,
            )
        )
    return history


def load_history(
    archive: Path, events: Path
) -> tuple[dict[str, list[dict]], list[History]]:
    """Return text-indexed syntax and aligned rows. Never extract files or infer gaps."""
    receipt = json.loads(
        _verified(RECEIPT.read_bytes().replace(b"\r\n", b"\n"), RECEIPT_SHA256)
    )
    pins, study = receipt["archive"], receipt["study"]
    _verified(archive.read_bytes(), pins["v8_sha256"])
    raw = _verified(events.read_bytes(), pins["sha256"])
    with zipfile.ZipFile(BytesIO(raw), "r") as source:
        manifest = json.loads(
            _verified(source.read("manifest.json"), pins["manifest_sha256"])
        )
        if manifest["v8_sha256"] != pins["v8_sha256"]:
            raise ValueError("Unexpected v8 reference in v11 archive")
        root = zipfile.Path(source)
        baseline = root / "baseline"
        _, cases = event_inputs.collect(archive, baseline)
        if len(cases) != study["historical"]["qwen"]["answers"]:
            raise ValueError("Unexpected v11 cohort size")
        syntax = capture_multifact_syntax.load(
            root / "syntax/trf.json",
            multifact_inputs.inputs(multifact_inputs.records(archive, baseline)),
            study["sources"]["trf"],
        )
        captures = json.loads(
            _verified(source.read("pairs.json"), study["sources"]["pairs"])
        )

        def trace(name):
            data = _verified(source.read("results/" + name), study["files"][name])
            return [json.loads(line) for line in data.splitlines()]

        previous, paired = trace("qwen-history.jsonl"), trace("paired-history.jsonl")

    history = _history(cases, captures["rows"], previous, paired)
    # Replay the original raw-response decoding, slot checks and diagnostic only.
    totals, replay = event_pairs.measure(cases, captures, previous)
    if replay != paired or totals != study["paired"]:
        raise ValueError("Frozen v11 paired decisions did not reproduce")
    return syntax, history
