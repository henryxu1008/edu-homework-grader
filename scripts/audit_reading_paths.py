"""Diagnose candidate selection and teacher safeguards from a verified study."""

import argparse
from collections import Counter, defaultdict
import hashlib
import io
import json
from pathlib import Path
import zipfile

from archive_reading_review import verify
from verify_reading_semantics import build_cases, content_for, read_inputs

PROVIDERS = ("official", "local")


def opportunities(required, options):
    """The first candidate is suggested. Forced means every option covers the gold set."""
    gold = set(required)
    paths = [set(map(int, option.split("+"))) for option in options]
    return {
        "total": 1,
        "no_options": int(not paths),
        "reachable": int(any(gold <= path for path in paths)),
        "exact_possible": int(gold in paths),
        "first_complete": int(bool(paths) and gold <= paths[0]),
        "forced_complete": int(bool(paths) and all(gold <= path for path in paths)),
    }


def point_audit(row, i, options):
    required = row["required_lines"][i]
    counts = opportunities(required, options)
    for model in PROVIDERS:
        cited = set(row[model + "_lines"][i])
        complete = set(required) <= cited
        accepted = i in row[model + "_hybrid"]
        counts.update(
            {
                model + "_missing": int(not cited),
                model + "_complete": int(complete),
                model + "_exact": int(set(required) == cited),
                model + "_accepted_incomplete": int(accepted and not complete),
                model + "_added_to_first": int(
                    complete and not counts["first_complete"]
                ),
                model + "_lost_from_first": int(
                    not complete and counts["first_complete"]
                ),
                model + "_voluntary_complete": int(
                    complete and not counts["forced_complete"]
                ),
                model + "_missed_reachable": int(counts["reachable"] and not complete),
            }
        )
    return counts


def safeguards(rows, model):
    counts, risks = Counter(), Counter()
    for row in rows:
        expected, raw, hybrid = row["expected"], row[model], row[model + "_hybrid"]
        if raw is None:
            counts["fallback"] += 1
            counts["fallback_correct"] += int(hybrid == expected)
            continue
        counts["correct_to_wrong"] += int(raw == expected != hybrid)
        counts["wrong_to_correct"] += int(raw != expected == hybrid)
        if not expected:
            counts["zero_protected"] += int(bool(raw) and not hybrid)
            counts["zero_new_miss"] += int(not raw and bool(hybrid))
        if row["kind"] == "paraphrase" and raw == expected != hybrid:
            counts["paraphrase_blocked"] += 1
            risks.update(
                {
                    risk
                    for i in set(expected) - set(hybrid)
                    for risk in row[model + "_points"][i]["risks"]
                }
            )
    return {**counts, "paraphrase_risks_by_answer": dict(risks)}


def audit(rows, cases):
    paths = defaultdict(Counter)
    for row, (request, old) in zip(rows, cases, strict=True):
        if row["kind"] not in ("standard", "paraphrase"):
            continue
        try:
            content = content_for(request, old)
        except ValueError:
            refs = [{} for _ in old.points]
        else:
            refs = json.loads(content)["points"]
        for i, (required, ref) in enumerate(
            zip(row["required_lines"], refs, strict=True)
        ):
            if len(required) < 2:
                continue
            stats = point_audit(row, i, ref.get("citation_options", []))
            group = row["id"][0]
            length = f"{len(required)}_lines"
            for scope in ("all", row["kind"], group, length, f"{group}_{length}"):
                paths[scope].update(stats)

    return {
        "paths": dict(paths),
        "safeguards": {
            group: {model: safeguards(subset, model) for model in PROVIDERS}
            for group, subset in [
                ("all", rows),
                *[
                    (g, [r for r in rows if r["id"][0] == g])
                    for g in sorted({r["id"][0] for r in rows})
                ],
            ]
        },
    }


def from_archive(path, digest):
    manifest = verify(path, digest)
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Archive changed during verification")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        root = zipfile.Path(archive)
        fixture, items, recorded = read_inputs(
            root / "sealed.json", root / "output/baseline.json"
        )
        summary = json.loads(archive.read("summary14.json"))
    if "citations" not in summary:
        raise ValueError("This audit requires per-point citation labels")
    result = audit(summary["rows"], build_cases(items, recorded))
    for model in PROVIDERS:
        counts = result["paths"]["all"]
        reference = summary["citations"][model]["combined"]
        if counts["total"] != reference["total"] or any(
            counts[model + "_" + key] != reference[key]
            for key in ("complete", "exact", "missing")
        ):
            raise ValueError("Citation totals do not agree")
    return {
        "archive_sha256": digest,
        "input_sha256": fixture,
        "version": manifest["version"],
        **result,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    print(json.dumps(from_archive(args.archive, args.sha256), indent=2, sort_keys=True))
