"""Offline development comparison on the *unblinded* v8 archive.

Use the project's Python environment and pass reading-review-v8.zip. No provider
calls, model inference or cache writes. Only the pinned code is unpacked temporarily.
The repository's v8 receipt fixes the archive and summary. Any change to the request
identity, model checks or passage citations invalidates this paired comparison.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from edu_grader.reading_role_review import review_roles
from edu_grader.semantic_review import Findings, ReviewedEvidence, content_for
from summarize_reading_semantics import checked, matches
from verify_reading_semantics import (
    LOCAL_MODEL,
    MODEL,
    STRUCTURED_SEALED,
    build_cases,
    check_identity,
    prediction_key,
    read_inputs,
)

RECEIPT = Path(__file__).resolve().parents[1] / "docs/examples/reading-v8-receipt.json"


def verify_frozen(path: Path, source: Path, receipt: dict) -> None:
    """Recompute all archived verdicts with the exact code that recorded them."""
    version = receipt["versions"]["v8"]
    code = source.read_bytes()
    if hashlib.sha256(code).hexdigest() != version["source_sha256"]:
        raise ValueError("Code does not match v8 receipt")
    with tempfile.TemporaryDirectory() as temp:
        with zipfile.ZipFile(io.BytesIO(code)) as bundle:
            bundle.extractall(temp)
        root = Path(temp) / "code-v8"
        modules = (
            "apps/api/src",
            "services/grader/src",
            "packages/processor-policy/src",
            "scripts",
        )
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                "scripts/archive_reading_review.py",
                "verify",
                str(path.resolve()),
                "--sha256",
                version["archive_sha256"],
            ],
            cwd=root,
            env=dict(
                os.environ,
                PYTHONPATH=os.pathsep.join(str(root / p) for p in modules),
                PYTHONUTF8="1",
            ),
            check=True,
            stdout=subprocess.PIPE,
        )
    manifest = json.loads(result.stdout)
    if (
        manifest["git_sha"] != version["git_sha"]
        or manifest["answers"] != receipt["answers"]
        or manifest["version"] != "v8"
    ):
        raise ValueError("Unexpected frozen study metadata")


def compare(expected, before, after):
    """Compare *sets of supported points*, including changed partial credit."""
    return {
        "answers": 1,
        "zero": int(not expected),
        "before_exact": int(before == expected),
        "after_exact": int(after == expected),
        "changed": int(before != after),
        "recovered": int(before != expected == after),
        "regressed": int(before == expected != after),
        "before_zero_errors": int(not expected and bool(before)),
        "after_zero_errors": int(not expected and bool(after)),
        "new_zero_errors": int(not expected and not before and bool(after)),
        "fixed_zero_errors": int(not expected and bool(before) and not after),
    }


def replay(entry, request, baseline, content, model, digest):
    key = prediction_key(model, content, digest)
    check_identity(entry, key, model, digest)
    if entry["state"] != "ok":
        return None, []
    findings = Findings.from_cache(content, entry["findings"])
    # The pinned verifier already compared the complete evidence for every
    # successful request. Validate the same bytes against today's Core contract.
    original = ReviewedEvidence.model_validate(entry["evidence"])
    checked(request, original)
    revised, reasons = review_roles(request, baseline, findings)
    # A rule experiment must leave the original model checks and quotes intact.
    for saved, point in zip(entry["evidence"]["points"], revised.points, strict=True):
        previous = saved["semantic"]
        current = point.semantic.model_dump()
        if saved["code"] != point.code or any(
            previous[k] != current[k]
            for k in ("checks", "source_quotes", "answer_quote", "previous_risks")
        ):
            raise ValueError("Changed model checks or quotations")
    return checked(request, revised), reasons


def record(report, row, provider, baseline, revised, reasons):
    before = row[provider + "_hybrid"]
    after = matches(baseline if revised is None else revised)
    delta = compare(row["expected"], before, after)
    report["all"].update(delta)
    report["group/" + row["id"][0]].update(delta)
    report["kind/" + row["kind"]].update(delta)
    report["states"][row[provider + "_state"]] += 1
    if revised is None:
        if before != after:
            raise ValueError("Archived fallback did not match baseline")
        return

    # Changed-risk counts overlap. Count each affected answer once per risk.
    touched = set()
    for i, (saved, point, reason) in enumerate(
        zip(row[provider + "_points"], revised.points, reasons, strict=True)
    ):
        state, sep, detail = reason.partition("/")
        if (
            not sep
            or not detail
            or state not in {"verified", "insufficient", "conflict", "unchanged"}
        ):
            raise ValueError("Unrecognized role assessment")
        report["point_reasons"][reason] += 1
        report["point_states"][state] += 1
        if i in row["expected"] and i in row[provider] and i not in before:
            report["previously_blocked_points"][reason] += 1
            report["previously_blocked_points/" + row["id"][0]][reason] += 1
        if (i in before) != (i in after):
            touched.update(saved["risks"] or point.risks)
            changed = (
                "corrected_points"
                if (i in after) == (i in row["expected"])
                else "regressed_points"
            )
            report[changed][reason] += 1
    for risk in touched:
        report["changed_by_risk/" + risk].update(delta)


def diagnose(path: Path, source: Path | None = None):
    receipt = json.loads(RECEIPT.read_bytes())
    version = receipt["versions"]["v8"]
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != version["archive_sha256"]:
        raise ValueError("Archive does not match v8 receipt")
    if source is None:
        source = path.with_name(version["source"])
        if not source.exists():
            source = path.parent / "reading-v8" / "replay-source" / version["source"]
    verify_frozen(path, source, receipt)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        raw = archive.read("summary14.json")
        if hashlib.sha256(raw).hexdigest() != version["summary_sha256"]:
            raise ValueError("Summary does not match v8 receipt")
        summary = json.loads(raw)
        root = zipfile.Path(archive)
        fixture, items, recorded = read_inputs(
            root / "sealed.json", root / "output/baseline.json"
        )
        if not (
            fixture == STRUCTURED_SEALED == summary["input_sha256"]
            and len(summary["rows"]) == receipt["answers"]
        ):
            raise ValueError("Unexpected study inputs")
        models = {
            "official": ("official", MODEL, None),
            "local": ("14b", LOCAL_MODEL, receipt["models"]["local_sha256"]),
        }
        results = {name: defaultdict(Counter) for name in models}
        cases = build_cases(items, recorded)
        for index, (row, (req, old)) in enumerate(
            zip(summary["rows"], cases, strict=True)
        ):
            if row["index"] != index or row["answer"] != req.text:
                raise ValueError("Unpaired answer")
            content = content_for(req, old)
            for provider, (folder, model, digest) in models.items():
                entry = json.loads(archive.read(f"output/{folder}/{index:03d}.json"))
                if row[provider + "_state"] != entry["state"]:
                    raise ValueError("Archived outcome does not match study")
                revised, reasons = replay(entry, req, old, content, model, digest)
                record(results[provider], row, provider, old, revised, reasons)
    return {
        "stage": "development replay only, v8 already unblinded",
        "archive_sha256": version["archive_sha256"],
        "frozen_revision": version["git_sha"],
        "fixture_sha256": fixture,
        "providers": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument(
        "--frozen-source", type=Path, help="Path to the pinned code-v8.zip"
    )
    args = parser.parse_args()
    print(
        json.dumps(diagnose(args.archive, args.frozen_source), sort_keys=True, indent=2)
    )
