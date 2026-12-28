"""Read the entire unblinded v8 cohort, keeping labels out of text inputs.

Only archived syntax is returned. No parser is run on uncovered documents.
Every point index, including indices in historical masks, is zero-based.
"""

from io import BytesIO
import json
from pathlib import Path
import zipfile

from capture_multifact_syntax import load
from diagnose_operands import V12, checked
from diagnose_relations import FULL
from freeze_reading_multifacts import load_baseline
from path_inputs import _bundle, _lines
from relation_archive import load_history
from summarize_reading_semantics import expected_points, metrics
from verify_reading_semantics import GROUPS, read_inputs

TEXTS = ("question", "material", "answer")


def _project(reference, items):
    """Cross-check summary identities and scores against the sealed inputs."""
    rows, audit = [], {}
    labels = ((it, a) for it in items for a in it["responses"])
    for i, (r, (item, response)) in enumerate(zip(reference, labels, strict=True)):
        n = len(item["facts"])
        if (
            r["index"] != i
            or r["id"] != item["id"]
            or r["id"][:1] not in GROUPS
            or r["kind"] != response["kind"]
            or r["question"] != item["prompt"]
            or r["material"] != item["material"]
            or r["answer"] != response["text"]
            or r["expected"] != expected_points(response, n)
            or len(r["official_points"]) != n
            or r["official_state"] != "ok"
        ):
            raise ValueError("Mismatched v8 identity or label")
        for field in ("expected", "baseline", "official", "official_hybrid"):
            slots = r[field]
            if slots != sorted(set(slots)) or any(
                type(j) is not int or not 0 <= j < n for j in slots
            ):
                raise ValueError("Invalid v8 point indices")
        rows.append({k: r[k] for k in ("index", *TEXTS)})
        original = (set(r["expected"]) & set(r["official"])) - set(r["official_hybrid"])
        audit[i] = dict(
            id=r["id"],
            group=r["id"][0],
            kind=r["kind"],
            points=n,
            subjects=[p["subject"] for p in r["official_points"]],
            expected=r["expected"],
            baseline=r["baseline"],
            official=r["official"],
            hybrid=r["official_hybrid"],
            original_blocked=sorted(original),
            v9=None,
            v9_blocked=[],
            v11_residual=[],
            candidates=[],
            residual=[],
            swapped=[],
            reasons={},
        )
    return rows, audit


def _attach_history(rows, audit, group_b, history, previous):
    """Reproduce historical selections without promoting candidates to grades."""
    selected = []
    indices = [i for i, a in audit.items() if a["group"] == "B"]
    for i, b in zip(indices, group_b, strict=True):
        a = audit[i]
        if (
            b["index"] != i
            or any(
                b[k] != a[k]
                for k in ("id", "kind", "points", "expected", "official", "hybrid")
            )
            or sorted(map(int, b["original_blocked"])) != a["original_blocked"]
            or sorted(map(int, b["blocked"]))
            != sorted(set(a["original_blocked"]) - set(b["before"]))
        ):
            raise ValueError("Mismatched v9 baseline")
        a["v9"] = b["before"]
        a["v9_blocked"] = sorted(map(int, b["blocked"]))
        if b["blocked"] or b["kind"] == "swapped":
            selected.append(b)

    for b, (r, baseline, _, _, prior, _), old in zip(
        selected, history, previous, strict=True
    ):
        i = b["index"]
        a = audit[i]
        if (
            old["index"] != i
            or baseline != b
            or any(r[k] != value for k, value in rows[i].items())
        ):
            raise ValueError("Mismatched v11/v12 identity")
        for j, p, d in zip(range(a["points"]), prior, old["decisions"], strict=True):
            group = "other"
            if b["kind"] == "swapped":
                group = "swapped"
                a["swapped"].append(j)
            elif j in a["v9_blocked"] and p["previous"] != "supported":
                group = "residual"
                a["v11_residual"].append(j)
                a["candidates" if d["candidate"] else "residual"].append(j)
            if d["group"] != group or (
                d["candidate"] and (group != "residual" or d["state"] != "supported")
            ):
                raise ValueError("Inconsistent v12 point group or candidate")
            a["reasons"][j] = d["reason"]


def syntax_coverage(rows, syntax):
    """All coverage denominators are answers, including partial coverage."""
    counts = {k: sum(r[k] in syntax for r in rows) for k in TEXTS}
    counts["complete"] = sum(all(r[k] in syntax for k in TEXTS) for r in rows)
    return counts


def _metadata(rows, syntax, audit, summary):
    counts = dict(
        answers=len(rows),
        questions=len({a["id"] for a in audit.values()}),
        points=sum(a["points"] for a in audit.values()),
        syntax_coverage=syntax_coverage(rows, syntax),
        scores={},
    )
    for key in ("baseline", "official", "hybrid"):
        field = "official_hybrid" if key == "hybrid" else key
        score = metrics(list(audit.values()), key)
        if score != summary["metrics"][field]:
            raise ValueError("Mismatched v8 reference metrics")
        counts["scores"][key] = score
    if any(counts[k] != summary[k] for k in ("answers", "questions")):
        raise ValueError("Incomplete v8 cohort")
    return counts


def load_cohort(
    archive: Path, events: Path, relations: Path
) -> tuple[list[dict], dict[str, list[dict]], dict[int, dict], dict]:
    """Return rows, text-indexed syntax, post-inference audit and aggregate metadata.

    The v9 per-answer baseline and subsequent masks are archived only for B.
    For all-group swapped controls, use kind rather than the v12 swapped mask.
    """
    with _bundle(relations, "reading-relations-v1.json", V12, "study") as (
        root,
        files,
        receipt,
    ):
        pins = receipt["study"]
        if files != receipt["files"] or files["inputs/full.json"] != FULL:
            raise ValueError("Mismatched v12 files")
        previous = _lines(root, files, "results/history.jsonl")
        syntax, history = load_history(archive, events)
        full = load(
            root / "inputs/full.json", sorted({r[0]["material"] for r in history}), FULL
        )
    with zipfile.ZipFile(BytesIO(checked(events, pins["v11_sha256"]))) as z:
        manifest, group_b = load_baseline(zipfile.Path(z, "baseline/"))
    if manifest["archive_sha256"] != pins["v8_sha256"]:
        raise ValueError("Inconsistent v8 reference")
    with zipfile.ZipFile(BytesIO(checked(archive, pins["v8_sha256"]))) as z:
        root = zipfile.Path(z)
        summary = json.loads(
            checked(root / "summary14.json", manifest["summary_sha256"])
        )
        digest, items, _ = read_inputs(
            root / "sealed.json", root / "output/baseline.json"
        )
        if not digest == summary["input_sha256"] == manifest["fixture_sha256"]:
            raise ValueError("Inconsistent v8 fixture")
    rows, audit = _project(summary["rows"], items)
    _attach_history(rows, audit, group_b, history, previous)
    # Exclude v11 controls and isolated quotations from the inference dictionary.
    syntax.update(full)
    syntax = {r[k]: syntax[r[k]] for r in rows for k in TEXTS if r[k] in syntax}
    return rows, syntax, audit, _metadata(rows, syntax, audit, summary)
