"""Freeze the v9 official replay on unblinded v8 data for offline development.

The complete B group is retained, including zero-credit, swapped and partial
answers. These labels are for evaluating decisions, never inputs to the grader.
Only verified cache entries are read. No model or provider is called.
"""

from __future__ import annotations

import argparse
from collections import Counter
from hashlib import sha256
import io
import json
from pathlib import Path
import zipfile

import diagnose_reading_roles as audit
from summarize_reading_semantics import expected_points, matches
from verify_reading_semantics import GROUPS

V9_REVISION = "dbdd2b05c53acc6b88a44b46b8ef0bc15136800e"
# Pin the reference *output*, including its JSONL digest. A later change to
# replay or to the selection policy must get a distinct development version.
BASELINE_MANIFEST_SHA256 = (
    "5999aee66858313a0589bbbb51f4a2b00b67f52deb0e20d90f5fda8506e2bbb5"
)


def _encode(value) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _point_row(row, request_key, before, reasons):
    """Use point identities, never a whole-answer score or a count of flags."""
    expected, official, hybrid = (
        row["expected"],
        row["official"],
        row["official_hybrid"],
    )
    original = (set(expected) & set(official)) - set(hybrid)
    complete = []
    blocked = {}
    for i, (required, cited, reason) in enumerate(
        zip(row["required_lines"], row["official_lines"], reasons, strict=True)
    ):
        if set(required) <= set(cited):
            complete.append(i)
        if i in original:
            blocked[str(i)] = reason
    if len(blocked) != len(original):
        raise ValueError("Unpaired scoring point")
    return {
        "index": row["index"],
        "id": row["id"],
        "kind": row["kind"],
        "points": len(reasons),
        "request_sha256": request_key,
        "expected": expected,
        "official": official,
        "hybrid": hybrid,
        "before": before,
        "complete": complete,
        "original_blocked": blocked,
        "blocked": {k: v for k, v in blocked.items() if int(k) not in before},
    }


def _replay(archive, receipt):
    raw = archive.read("summary14.json")
    if sha256(raw).hexdigest() != receipt["versions"]["v8"]["summary_sha256"]:
        raise ValueError("Summary does not match v8 receipt")
    summary = json.loads(raw)
    root = zipfile.Path(archive)
    fixture, items, recorded = audit.read_inputs(
        root / "sealed.json", root / "output/baseline.json"
    )
    if not (
        fixture
        == audit.STRUCTURED_SEALED
        == summary["input_sha256"]
        == receipt["models"]["fixture_sha256"]
        and len(summary["rows"]) == receipt["answers"]
        and receipt["models"]["official"] == audit.MODEL
    ):
        raise ValueError("Unexpected study inputs")
    cases = audit.build_cases(items, recorded)
    labels = ((item, a) for item in items for a in item["responses"])
    rows = []
    for index, (row, (req, old), (item, answer)) in enumerate(
        zip(summary["rows"], cases, labels, strict=True)
    ):
        if (
            row["index"] != index
            or row["id"] != item["id"]
            or row["kind"] != answer["kind"]
            or row["expected"] != expected_points(answer, len(old.points))
            or row["answer"] != req.text
            or row["official_state"] != "ok"
        ):
            raise ValueError("Unpaired or incomplete official response")
        entry = json.loads(archive.read(f"output/official/{index:03d}.json"))
        if entry["state"] != row["official_state"]:
            raise ValueError("Archived outcome does not match study")
        revised, reasons = audit.replay(
            entry, req, old, audit.content_for(req, old), audit.MODEL, None
        )
        rows.append(_point_row(row, entry["key"], matches(revised), reasons))
    return rows


def _stats(rows):
    return {
        "questions": len({r["id"] for r in rows}),
        "answers": len(rows),
        "points": sum(r["points"] for r in rows),
        "exact": sum(r["before"] == r["expected"] for r in rows),
        "zero": sum(not r["expected"] for r in rows),
        "zero_errors": sum(not r["expected"] and bool(r["before"]) for r in rows),
        "swapped": sum(r["kind"] == "swapped" for r in rows),
        "swapped_errors": sum(
            r["kind"] == "swapped" and bool(r["before"]) for r in rows
        ),
        "kinds": dict(Counter(r["kind"] for r in rows)),
    }


def _cohort(rows):
    affected = [r for r in rows if r["blocked"]]
    return {
        "original_points": sum(len(r["original_blocked"]) for r in rows),
        "points": sum(len(r["blocked"]) for r in affected),
        "answers": len(affected),
        "questions": len({r["id"] for r in affected}),
        "dual_points": sum(len(r["blocked"]) for r in affected if r["points"] == 2),
        "complete_points": sum(
            int(i) in r["complete"] for r in affected for i in r["blocked"]
        ),
        "reasons": dict(Counter(v for r in affected for v in r["blocked"].values())),
    }


def _bundle(rows, receipt):
    groups = {g: [r for r in rows if r["id"].startswith(g)] for g in GROUPS}
    cohort = groups["B"]
    payload = b"".join(map(_encode, cohort))
    version = receipt["versions"]["v8"]
    manifest = {
        "schema_version": "reading-multifacts-baseline-v1",
        "stage": "development only, unblinded v8",
        "model_requests": 0,
        "provider": "official",
        "group": "B",
        "point_index_base": 0,
        "v9_revision": V9_REVISION,
        "frozen_revision": version["git_sha"],
        "archive_sha256": version["archive_sha256"],
        "source_sha256": version["source_sha256"],
        "summary_sha256": version["summary_sha256"],
        "fixture_sha256": receipt["models"]["fixture_sha256"],
        "baseline_sha256": sha256(payload).hexdigest(),
        "global": _stats(rows),
        "groups": {group: _stats(part) for group, part in groups.items()},
        "cohort": _cohort(cohort),
    }
    return manifest, payload


def _verify_manifest(raw: bytes) -> None:
    if sha256(raw).hexdigest() != BASELINE_MANIFEST_SHA256:
        raise ValueError("Development manifest differs from the pinned v9 reference")


def load_baseline(directory: Path) -> tuple[dict, list[dict]]:
    raw = (directory / "manifest.json").read_bytes()
    _verify_manifest(raw)
    manifest = json.loads(raw)
    data = (directory / "baseline.jsonl").read_bytes()
    if sha256(data).hexdigest() != manifest["baseline_sha256"]:
        raise ValueError("Development baseline digest mismatch")
    return manifest, [json.loads(line) for line in data.splitlines()]


def freeze(archive: Path, directory: Path, source: Path | None = None) -> dict:
    if directory.exists():
        raise FileExistsError(directory)
    receipt = json.loads(audit.RECEIPT.read_bytes())
    version = receipt["versions"]["v8"]
    data = archive.read_bytes()
    if sha256(data).hexdigest() != version["archive_sha256"]:
        raise ValueError("Archive does not match v8 receipt")
    if source is None:
        source = archive.with_name(version["source"])
        if not source.exists():
            source = archive.parent / "reading-v8" / "replay-source" / version["source"]
    audit.verify_frozen(archive, source, receipt)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        manifest, payload = _bundle(_replay(z, receipt), receipt)
    raw = _encode(manifest)
    _verify_manifest(raw)
    # Only one writer can create the directory. The manifest is published last.
    directory.mkdir(parents=True, exist_ok=False)
    with (directory / "baseline.jsonl").open("xb") as stream:
        stream.write(payload)
    with (directory / "manifest.json").open("xb") as stream:
        stream.write(raw)
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument(
        "directory", type=Path, help="New, non-existing output directory"
    )
    parser.add_argument("--frozen-source", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(freeze(args.archive, args.directory, args.frozen_source), indent=2)
    )
