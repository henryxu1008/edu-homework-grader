"""Offline audit of one-response-at-a-time semantic review attempts and their fallbacks."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import median, quantiles

from edu_grader.semantic_review import Findings, content_for, reconcile
from edu_grader_api.services.reading_assistance import reading_assistance
from verify_reading_semantics import (
    GROUPS,
    LARGE_SEALED,
    LOCAL_MODEL,
    MODEL,
    build_cases,
    check_identity,
    model_digest,
    prediction_key,
    read_inputs,
)


class Replay:
    def __init__(self, evidence):
        self.evidence = evidence

    def reading_assistance(self, *args, **kwargs):
        return self.evidence.model_dump()


def checked(req, evidence):
    """Run the real Core validator instead of accepting model-provided quotations."""
    return reading_assistance(
        Replay(evidence),
        task_id="synthetic",
        version=1,
        rule=req.rule.model_dump(),
        answer={"format": "text-v1", "text": req.text},
        prompt=req.prompt,
        reading_material=req.reading_material,
    )


def matches(evidence):
    return [i for i, p in enumerate(evidence.points) if not p.risks]


def expected_points(answer, count):
    if answer["score"] == 0:
        return []
    if answer["score"] == 1:
        return list(range(count))
    if count != 2 or answer["score"] != 0.5 or answer["supported_index"] not in (0, 1):
        raise ValueError("Unscorable synthetic answer")
    return [answer["supported_index"]]


def metrics(rows, key):
    def count(kind):
        items = [r for r in rows if r["kind"] == kind]
        return sum(r[key] == r["expected"] for r in items)

    return {
        "exact": sum(r[key] == r["expected"] for r in rows),
        "missed_zero": sum(not r["expected"] and bool(r[key]) for r in rows),
        "missed_relation": sum(r["kind"] == "relation" and bool(r[key]) for r in rows),
        "missed_swapped": sum(r["kind"] == "swapped" and bool(r[key]) for r in rows),
        "no_decision": sum(r[key] is None for r in rows),
        "standard": count("standard"),
        "paraphrase": count("paraphrase"),
        "partial": count("partial"),
        "recovered": sum(r[key] == r["expected"] != r["baseline"] for r in rows),
        "regressions": sum(r[key] != r["expected"] == r["baseline"] for r in rows),
    }


def breakdown(rows):
    states = {
        name: Counter(row[name + "_state"] for row in rows)
        for name in ("official", "local")
    }
    return {
        "questions": len({row["id"] for row in rows}),
        "answers": len(rows),
        "kinds": Counter(row["kind"] for row in rows),
        "zero": sum(not row["expected"] for row in rows),
        "states": states,
        "fallbacks": {k: len(rows) - counts["ok"] for k, counts in states.items()},
        "metrics": {
            k: metrics(rows, k)
            for k in (
                "baseline",
                "official",
                "official_hybrid",
                "local",
                "local_hybrid",
            )
        },
    }


def summarize(
    fixture: Path,
    baseline: Path,
    local: Path,
    official: Path,
    local_sha256: str | None = None,
):
    if local_sha256 is not None:
        model_digest(local_sha256)
    digest, items, recorded = read_inputs(fixture, baseline)
    cases = build_cases(items, recorded)
    labels = [(item, ans) for item in items for ans in item["responses"]]
    timing = {
        "local": [],
        "official": [],
        "baseline": [r["seconds"] for r in recorded["rows"]],
    }
    tokens = Counter()
    rows = []
    for index, ((req, old), (item, a)) in enumerate(zip(cases, labels, strict=True)):
        checked(req, old)
        row = {
            "id": item["id"],
            "kind": a["kind"],
            "expected": expected_points(a, len(old.points)),
            "baseline": matches(old),
            "index": index,
            "question": req.prompt,
            "answer": req.text,
            "material": req.reading_material,
            "v2_risks": [p.risks for p in old.points],
        }
        for provider, folder, model, expected_digest in (
            ("official", official, MODEL, None),
            ("local", local, LOCAL_MODEL, local_sha256),
        ):
            raw, hybrid = provider, provider + "_hybrid"
            row[raw] = None
            row[hybrid] = row["baseline"]
            try:
                content = content_for(req, old)
            except ValueError:
                row[provider + "_state"] = "unavailable_reference"
                continue
            entry = json.loads((folder / f"{index:03d}.json").read_bytes())
            key = prediction_key(model, content, expected_digest)
            check_identity(entry, key, model, expected_digest)
            row[provider + "_state"] = entry["state"]
            timing[provider].append(entry["seconds"])
            if provider == "official":
                tokens.update(entry.get("usage", {}))
            if entry["state"] != "ok":
                continue
            revised = reconcile(req, old, Findings.model_validate(entry["findings"]))
            if revised.model_dump() != entry["evidence"]:
                raise ValueError("Evidence did not replay")
            validated = checked(req, revised)
            row[provider + "_points"] = [p.model_dump() for p in validated.points]
            row[raw] = [
                i
                for i, p in enumerate(validated.points)
                if p.semantic.status == "supported"
            ]
            row[hybrid] = matches(validated)
        rows.append(row)
    latency = {}
    for name, samples in timing.items():
        if not samples:
            latency[name] = {"median": None, "p95": None}
            continue
        p95 = samples[0]
        if len(samples) > 1:
            p95 = quantiles(samples, n=20, method="inclusive")[-1]
        latency[name] = {"median": round(median(samples), 3), "p95": round(p95, 3)}
    groups = {}
    if digest == LARGE_SEALED:
        for group in GROUPS:
            groups[group] = breakdown([r for r in rows if r["id"][0] == group])
    return {
        "input_sha256": digest,
        "local_sha256": local_sha256,
        "rows": rows,
        "timing": latency,
        "tokens": tokens,
        "groups": groups,
        **breakdown(rows),
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for field in ("fixture", "baseline", "local", "official", "output"):
        cli.add_argument(field, type=Path)
    cli.add_argument(
        "--local-sha256",
        type=model_digest,
        help="Expected local model SHA-256 (omit for legacy runs).",
    )
    args = cli.parse_args()
    result = summarize(
        args.fixture, args.baseline, args.local, args.official, args.local_sha256
    )
    args.output.write_text(json.dumps(result, ensure_ascii=False), encoding="utf8")
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, indent=2))
