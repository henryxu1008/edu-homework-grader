"""Offline contrast study on independently frozen synthetic and unblinded data."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path

from capture_multifact_syntax import load
from freeze_reading_multifacts import BASELINE_MANIFEST_SHA256
from multifact_inputs import FIXTURE_SHA256, contrasts, inputs, records

from edu_grader.reading_multifact_extraction import evaluate, extract
from edu_grader.reading_multifact_links import aliases, grounded
from edu_grader.reading_multifact_review import Target, propose
from edu_grader.reading_multifacts import Fact, compare

SCHEMA = "reading-multifacts-study-v1"


def _encode(doc):
    return (json.dumps(doc, sort_keys=True, separators=(",", ":")) + "\n").encode()


def code_digests():
    """Bind local experiment modules including uncommitted changes and shared logic."""
    root = Path(__file__).resolve().parents[1]
    files = [
        *sorted((root / "scripts").glob("*multifact*.py")),
        *sorted((root / "services/grader/src/edu_grader").glob("reading*.py")),
    ]
    return {
        f.relative_to(root).as_posix(): sha256(
            f.read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        for f in files
    }


def _matrix(rows):
    counts = Counter()
    categories = Counter()
    for kind, expected, predicted in rows:
        categories[kind] += int(expected == predicted)
        counts["answers"] += 1
        counts["exact"] += int(expected == predicted)
        for key, state in zip(expected, predicted, strict=True):
            counts["points"] += 1
            counts["correct"] += int(key == state)
            counts["false_support"] += int(key != "supported" and state == "supported")
            counts["false_conflict"] += int(key != "conflict" and state == "conflict")
            counts["correct_" + key] += int(key == state)
            counts["expected_" + key] += 1
    return {**counts, "exact_by_kind": dict(categories)}


def synthetic(syntax, enhanced):
    ideal, parsed, trace = [], [], []
    for group in contrasts():
        targets = [
            Fact(**{k: p[k] for k in Fact.__annotations__}) for p in group["points"]
        ]
        names = [
            aliases(
                p["owner"],
                tuple(group["passage"][i - 1] for i in p["lines"]),
                syntax,
                rivals=tuple(t.owner for t in targets if t.owner != p["owner"]),
            )
            for p in group["points"]
        ]
        for a in group["answers"]:
            text = a["text"]
            obs = extract(text, syntax[text], enhanced=enhanced)
            vs = evaluate(targets, obs, names)
            oracle = compare(targets, [Fact(**f) for f in a["facts"]])
            ideal.append((a["kind"], a["states"], [v.state for v in oracle]))
            parsed.append((a["kind"], a["states"], [v.state for v in vs]))
            trace.append(
                dict(
                    group=group["id"],
                    kind=a["kind"],
                    observations=[asdict(o) for o in obs],
                    outcomes=[asdict(v) for v in vs],
                )
            )
    return {"annotated": _matrix(ideal), "extracted": _matrix(parsed)}, trace


def _targets(row):
    targets = []
    for point, fit in zip(row["official_points"], row["official_fit"], strict=True):
        sem = point["semantic"]
        checks = sem["checks"]
        quotes = tuple(sem["source_quotes"])
        eligible = (
            sem["status"] == "supported"
            and fit == "complete"
            and bool(point["risks"])
            and set(point["risks"]) <= {"quantity", "ownership"}
            and set(sem["previous_risks"]) <= {"quantity", "ownership"}
            and all(
                checks[k] == "aligned"
                for k in ("actor", "action", "object", "relation", "quantity")
            )
            and point["context"]["source"].strip() in [q.strip() for q in quotes]
            and point["context"]["anchor"].casefold() == point["evidence"].casefold()
        )
        targets.append(
            Target(
                point["subject"],
                point["evidence"],
                quotes,
                eligible,
                sem["answer_quote"] or "",
            )
        )
    return targets


def audit_paths(pairs, syntax):
    """Label-based diagnostic, isolated from scoring. Swap only the named owner."""
    totals = Counter()
    for row, b in pairs:
        targets = _targets(row)
        if len(targets) != 2:
            continue
        for i, t in enumerate(targets):
            other = targets[1 - i].owner
            actual = grounded(
                t.owner, t.reference, t.citations, syntax, rivals=(other,)
            )
            swapped = grounded(
                other, t.reference, t.citations, syntax, rivals=(t.owner,)
            )
            for label, include in (
                ("complete", i in b["complete"]),
                ("blocked", str(i) in b["blocked"]),
            ):
                if include:
                    totals[label] += 1
                    totals[label + "_linked"] += int(bool(actual))
                    totals[label + "_wrong_owner"] += int(bool(swapped))
    return dict(totals)


def development(pairs, syntax, enhanced):
    total = Counter()
    remaining = defaultdict(Counter)
    trace = []
    for row, b in pairs:
        # Only text, point identities, frozen model checks and their own
        # admissible quotes cross this boundary. Labels are scored afterwards.
        obs, decisions = propose(
            row["question"], row["answer"], _targets(row), syntax, enhanced=enhanced
        )
        candidates = {
            i for i, d in enumerate(decisions) if d.verdict.state == "supported"
        }
        before = set(b["before"])
        after = before | candidates
        expected = set(b["expected"])
        added = after - before
        total.update(
            answers=1,
            before_exact=int(before == expected),
            after_exact=int(after == expected),
            recovered_answers=int(before != expected == after),
            regressed_answers=int(before == expected != after),
            new_false_support=len(added - expected),
            new_without_complete_citations=len(added - set(b["complete"])),
            recovered_blocked=sum(str(i) in b["blocked"] for i in added),
            blocked=len(b["blocked"]),
            zero=int(not expected),
            before_zero_errors=int(not expected and bool(before)),
            after_zero_errors=int(not expected and bool(after)),
            swapped=int(b["kind"] == "swapped"),
            swapped_errors=int(b["kind"] == "swapped" and bool(after)),
        )
        # A failed source check may mask a simultaneous lack of answer
        # evidence. Preserve both dimensions, counted once per residual point.
        for key in b["blocked"]:
            i = int(key)
            if i in added:
                continue
            verdict = decisions[i].verdict
            stage = "no_observations"
            if obs:
                stage = "unassigned" if verdict.observation is None else "assigned"
            remaining[verdict.reason][stage] += 1
        trace.append(
            dict(
                index=b["index"],
                added=sorted(added),
                observations=[asdict(o) for o in obs],
                decisions=[asdict(d) for d in decisions],
            )
        )
    return dict(
        **total,
        remaining_reasons={k: sum(v.values()) for k, v in remaining.items()},
        remaining_by_assignment={k: dict(v) for k, v in remaining.items()},
    ), trace


def study(archive, baseline, cache, digest, output):
    if output.exists():
        raise FileExistsError(output)
    pairs = records(archive, baseline)
    syntax = load(cache, inputs(pairs), digest)
    meta = json.loads(cache.read_bytes())
    report = dict(
        schema_version=SCHEMA,
        purpose="development only, unblinded v8 and synthetic contrasts",
        code_sha256=code_digests(),
        baseline_manifest_sha256=BASELINE_MANIFEST_SHA256,
        contrasts_sha256=FIXTURE_SHA256,
        syntax_sha256=digest,
        parser={k: v for k, v in meta.items() if k != "documents"},
        libraries={
            m: version(m) for m in ("scipy", "networkx", "number-parser", "pint")
        },
        new_provider_calls=0,
        arms={},
    )
    files = {}
    for enhanced in [False, True] if meta["pybart_version"] else [False]:
        arm = "enhanced" if enhanced else "basic"
        contrasts_report, examples = synthetic(syntax, enhanced)
        replay, rows = development(pairs, syntax, enhanced)
        data = b"".join(map(_encode, examples + rows))
        files[arm + ".jsonl"] = data
        report["arms"][arm] = {
            **contrasts_report,
            "development": replay,
            "trace_sha256": sha256(data).hexdigest(),
        }
    report["paths"] = audit_paths(pairs, syntax)
    if (
        report["code_sha256"] != code_digests()
        or sha256(cache.read_bytes()).hexdigest() != digest
    ):
        raise ValueError("Experiment code or syntax changed during evaluation")
    output.mkdir()
    for name, raw in files.items():
        with (output / name).open("xb") as stream:
            stream.write(raw)
    with (output / "report.json").open("xb") as stream:
        stream.write(_encode(report))
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ("archive", "baseline", "cache", "output"):
        cli.add_argument(arg, type=Path)
    cli.add_argument("--sha256", required=True)
    args = cli.parse_args()
    print(
        json.dumps(
            study(args.archive, args.baseline, args.cache, args.sha256, args.output),
            indent=2,
        )
    )
