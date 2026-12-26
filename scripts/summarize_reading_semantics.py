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
    CITATION_SEALED,
    EXPANDED_SEALED,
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


def citation_metrics(rows, provider, kind):
    """Audit each multi-line positive point, including points that fell back to v2."""
    total = complete = exact = accepted = accepted_complete = missing = 0
    required = cited = correct = 0
    for row in rows:
        if row["kind"] not in ("standard", "paraphrase"):
            continue
        if kind != "combined" and row["kind"] != kind:
            continue
        for i, (expected, actual) in enumerate(
            zip(row["required_lines"], row[provider + "_lines"], strict=True)
        ):
            if len(expected) < 2:
                continue
            needed, quoted = set(expected), set(actual)
            full = needed <= quoted
            safe = i in row[provider + "_hybrid"]
            total += 1
            complete += full
            exact += needed == quoted
            accepted += safe
            accepted_complete += safe and full
            missing += not quoted
            required += len(needed)
            cited += len(quoted)
            correct += len(needed & quoted)
    return {
        "total": total,
        "complete": complete,
        "exact": exact,
        "accepted": accepted,
        "accepted_complete": accepted_complete,
        "accepted_without_full": accepted - accepted_complete,
        "missing": missing,
        "required": required,
        "cited": cited,
        "correct": correct,
        "precision": correct / cited if cited else None,
    }


def breakdown(rows):
    states = {
        name: Counter(row[name + "_state"] for row in rows)
        for name in ("official", "local")
    }
    result = {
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
    if rows and "required_lines" in rows[0]:
        result["citations"] = {
            provider: {
                kind: citation_metrics(rows, provider, kind)
                for kind in ("standard", "paraphrase", "combined")
            }
            for provider in ("official", "local")
        }
    return result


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
    if digest in (CITATION_SEALED, *EXPANDED_SEALED) and local_sha256 is None:
        raise ValueError("Annotated local runs require --local-sha256")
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
        if digest in (CITATION_SEALED, *EXPANDED_SEALED):
            row["required_lines"] = [fact["lines"] for fact in item["facts"]]
        for provider, folder, model, expected_digest in (
            ("official", official, MODEL, None),
            ("local", local, LOCAL_MODEL, local_sha256),
        ):
            raw, hybrid = provider, provider + "_hybrid"
            row[raw] = None
            row[hybrid] = row["baseline"]
            if digest in (CITATION_SEALED, *EXPANDED_SEALED):
                row[provider + "_lines"] = [[] for _ in old.points]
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
            findings = Findings.from_cache(content, entry["findings"])
            revised = reconcile(req, old, findings)
            if revised.model_dump() != entry["evidence"]:
                raise ValueError("Evidence did not replay")
            validated = checked(req, revised)
            if digest in (CITATION_SEALED, *EXPANDED_SEALED):
                # reconcile binds each ID to its literal span. Only expose IDs
                # after replay agrees with the cache and Core verifies the quotes.
                row[provider + "_lines"] = [
                    sorted(p.source_ids) for p in findings.points
                ]
            if digest in EXPANDED_SEALED:
                row[provider + "_fit"] = [p.answer_fit for p in findings.points]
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
    if digest in (LARGE_SEALED, CITATION_SEALED, *EXPANDED_SEALED):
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
