"""Project the frozen operand cohort into text inputs and separate audit rows."""

from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import zipfile

from capture_multifact_syntax import load
from diagnose_operands import V12, checked
from diagnose_relations import BASE, FULL
from relation_archive import load_history

PILOT = "7ba3c0f69e428d9706bfabdfb5646c7138a5a2182028a08454d27044af6b6a08"
_TARGETS = ("unbound_delta", "operation_disagreement")


@contextmanager
def _bundle(path, name, digest, metadata):
    file = BASE.parent / "docs/examples" / name
    receipt = json.loads(checked(file, digest, text=True))
    pins = receipt["archive"]
    with zipfile.ZipFile(BytesIO(checked(path, pins["sha256"]))) as z:
        root = zipfile.Path(z)
        manifest = json.loads(checked(root / "manifest.json", pins["manifest_sha256"]))
        if manifest["metadata"] != receipt[metadata]:
            raise ValueError("Mismatched study metadata")
        yield root, manifest["files"], receipt


def _lines(root, files, name):
    raw = checked(root / name, files[name])
    return [json.loads(line) for line in raw.splitlines()]


def _pilot(path):
    with _bundle(path, "operand-pilot-v1.json", PILOT, "metadata") as (
        root,
        files,
        receipt,
    ):
        report = json.loads(checked(root / "report.json", files["report.json"]))
        if receipt["metadata"]["v12_receipt"] != V12 or report != receipt["report"]:
            raise ValueError("Mismatched pilot report or v12 reference")
        trace = _lines(root, files, "trace.jsonl")
    return [(t["index"], t["slot"], t["group"]) for t in trace], report["historical"]


def _select(rows, previous):
    """Reproduce the old study's selection without consulting new annotations."""
    for (row, _, left, right, _, _), old in zip(rows, previous, strict=True):
        if row["index"] != old["index"]:
            raise ValueError("Mismatched v12 answer identity")
        for slot, (source, answer, decision) in enumerate(
            zip(left, right, old["decisions"], strict=True)
        ):
            group = decision["group"]
            if group == "residual" and decision["reason"] in _TARGETS:
                group = decision["reason"]
            elif group != "swapped":
                continue
            if len(source) != 6 or len(answer) != 6:
                raise ValueError("Expected six-field v11 evidence")
            yield row, slot, group, source[1], answer[1]


def _project(rows, previous, trace, totals, docs):
    selected = list(_select(rows, previous))
    expected = [(r["index"], i, g) for r, i, g, _, _ in selected]
    if trace != expected or Counter(g for _, _, g in trace) != {
        g: totals[g]["points"] for g in (*_TARGETS, "swapped")
    }:
        raise ValueError("Pilot point selection differs from v12")

    targets = [r for r, _, group, _, _ in selected if group != "swapped"]
    texts = {r["material"] for r in targets}
    if (
        len(texts) != totals["all"]["selected_sources"]
        or len({r["index"] for r in targets}) != totals["all"]["selected_answers"]
        or len(texts) != len(docs)
    ):
        raise ValueError("Unexpected target cohort size")
    owners, history = {}, []
    for row, slot, group, source, answer in selected:
        text = row["material"]
        if text not in texts:
            continue
        # The blind IDs are prefixes for lookup only. Check both full strings.
        key = sha256(text.encode()).hexdigest()[:10]
        doc = docs.get(key)
        if (
            not doc
            or doc["id"] != key
            or doc["text"] != text
            or " ".join(doc["lines"]) != text
            or doc["question"] != row["question"]
        ):
            raise ValueError("Mismatched blind document or question")
        subjects = tuple(p["subject"] for p in row["official_points"])
        if (
            len(subjects) != 2
            or not all(subjects)
            or owners.setdefault(key, subjects) != subjects
        ):
            raise ValueError("Inconsistent original subjects across answers")
        history.append((key, row["index"], slot, group, source, answer))
    return owners, history


def load_inputs(
    archive: Path, events: Path, relations: Path, pilot: Path, docs: dict
) -> tuple[dict, dict, list]:
    """Return full syntax and original subjects. The third result is audit-only."""
    trace, totals = _pilot(pilot)
    with _bundle(relations, "reading-relations-v1.json", V12, "study") as (
        root,
        files,
        receipt,
    ):
        if files != receipt["files"] or files["inputs/full.json"] != FULL:
            raise ValueError("Mismatched v12 files")
        previous = _lines(root, files, "results/history.jsonl")
        _, rows = load_history(archive, events)
        owners, history = _project(rows, previous, trace, totals, docs)
        full = load(
            root / "inputs/full.json", sorted({r[0]["material"] for r in rows}), FULL
        )
    syntax = {d["text"]: full[d["text"]] for d in docs.values()}
    return syntax, owners, history
