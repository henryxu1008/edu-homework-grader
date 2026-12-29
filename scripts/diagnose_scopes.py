"""Versioned offline multi-event replay with an immutable v16 parent."""

import argparse
from hashlib import sha256
from importlib.metadata import version
from io import BytesIO
import json
from pathlib import Path
import zipfile

from diagnose_operands import checked
from diagnose_relations import BASE, _json
from diagnose_responses import V14
from diagnose_triads import supplement
from freeze_relations import freeze
from path_inputs import _bundle, _lines
from relation_paths import Document
from scope_audit import annotated, history, synthetic
from scope_compose import project
from scope_pins import PARENT, PRIVATE
from scope_query import SCHEMA
from scope_receipts import FIRST, ALGORITHM, INPUT_COMMIT
from scope_roles import route_audit
from triad_inputs import load_cohort


def scripts(prior):
    for path, pin in prior.items():
        checked(BASE.parent / path, pin, text=True)
    files = [
        *BASE.glob("*scope*.py"),
        *BASE.glob("tests/test_scope*.py"),
        *BASE.glob("tests/fixtures/scope_*_v1.json"),
    ]
    return prior | {
        f.relative_to(BASE.parent).as_posix(): sha256(
            f.read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        for f in files
    }


def reconstruct(rows, syntax, previous, vocabulary):
    results = []
    for r, before in zip(rows, previous, strict=True):
        if r["index"] != before["index"]:
            raise ValueError("Changed answer sequence")
        q, s, a = (
            Document(r[name], syntax[r[name]], {})
            for name in ("question", "material", "answer")
        )
        result = project(q, s, a, vocabulary)
        result["index"] = r["index"]
        result["routes"] = route_audit(q, s, a, result, before, vocabulary)
        results.append(result)
    return results


def join_points(labels, results, previous, audits):
    points = []
    for row, audit in zip(results, audits, strict=True):
        i = row["index"]
        label = labels[i]
        if i != audit["index"] or len(audit["decisions"]) != label["points"]:
            raise ValueError("Misaligned v14 question audit")
        routes = {
            x["match"]["index"]: x
            for x in row["routes"]
            if x["match"]["state"] == "matched"
        }
        for slot in range(label["points"]):
            decision = audit["decisions"][slot]
            if decision["slot"] != slot or ("residual" in decision["masks"]) != (
                slot in label["residual"]
            ):
                raise ValueError("Misaligned v14 point")
            route = routes.get(decision["position"])
            evidence = "unlocated"
            if route:
                evidence = (
                    "both"
                    if route["source"] and route["answer"]
                    else "source"
                    if route["source"]
                    else "answer"
                    if route["answer"]
                    else "question_only"
                )
            points.append(
                dict(
                    evidence=evidence,
                    variable=route["variable"] if route else None,
                    shared_role=bool(route and route["common_roles"]),
                    index=i,
                    slot=slot,
                    action="teacher_review",
                    residual=slot in label["residual"],
                    swapped=label["kind"] == "swapped",
                    answer_state=row["state"],
                    reason=row["reason"],
                )
            )
    for now, old in zip(points, previous, strict=True):
        if any(
            now[k] != old[k] for k in ("index", "slot", "residual", "swapped", "action")
        ):
            raise ValueError("Different point cohort")
    return points


def study(archive, events, relations, triads, parent, folder, output):
    rows, old, labels, baseline = load_cohort(archive, events, relations)
    with _bundle(triads, "reading-triad-v1.json", V14, "metadata") as (root, pins, v14):
        syntax, coverage = supplement(root, rows, old)
        audits = _lines(root, pins, "results/audit.jsonl")
    with _bundle(parent, "reading-kernel-v1.json", PARENT, "metadata") as (
        root,
        files,
        v16,
    ):
        previous = _lines(root, files, "results/answers.jsonl")
        prior_points = _lines(root, files, "results/points.jsonl")
    if baseline != v16["report"]["baseline"] or coverage != v14["report"]["parser"]:
        raise ValueError("Mismatched prior replay")
    code = scripts(v16["metadata"]["scripts"])
    raw = {n: checked(folder / n, pin) for n, pin in PRIVATE.items()}
    vocab = json.loads(raw["verbnet.json"])
    results = reconstruct(rows, syntax, previous, vocab["verbs"])
    points = join_points(labels, results, prior_points, audits)
    controls, checks, held = synthetic()
    if held & {r["question_sha256"] for r in results}:
        raise ValueError("Reused synthetic question")
    diagnostic, annotations = annotated(rows, results, points, syntax, raw)
    report = dict(
        baseline=baseline,
        history=history(results, points),
        diagnostic=diagnostic,
        synthetic=controls,
    )
    meta = dict(
        schema=SCHEMA,
        revision=2,
        superseded_candidate="b3028a8e03c8ae5e63834d7dd371aeb6905434834eab6b7550f9d80107cd6705",
        prior_receipt=PARENT,
        action="teacher_review",
        development_only=True,
        input_commit=INPUT_COMMIT,
        algorithm=ALGORITHM,
        first_sha256=FIRST,
        scripts=code,
        inputs=PRIVATE,
        verbnet=dict(
            reader=vocab["reader"], corpus=vocab["corpus"], lemmas=len(vocab["verbs"])
        ),
        packages={n: version(n) for n in v16["metadata"]["packages"]},
    )
    return save(
        output,
        raw,
        report,
        meta,
        dict(answers=results, points=points, targets=annotations, controls=checks),
    )


def save(output, raw, report, metadata, bundles):
    output.mkdir(parents=True, exist_ok=False)
    staged = {}
    members = (
        raw
        | {"report.json": _json(report)}
        | {
            f"results/{key}.jsonl": b"".join(map(_json, rows))
            for key, rows in bundles.items()
        }
    )
    for name, data in members.items():
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(data)
        staged[name] = path
    archive = freeze(output / (SCHEMA + ".zip"), staged, metadata)
    receipt = dict(metadata=metadata, archive=archive, report=report)
    with (output / "receipt.json").open("xb") as stream:
        stream.write((json.dumps(receipt, sort_keys=True, indent=2) + "\n").encode())
    return receipt


def run(archive, events, relations, triads, parent, inputs, output):
    args = archive, events, relations, triads, parent
    if inputs.is_dir():
        return study(*args, inputs, output)
    expected = json.loads(
        (BASE.parent / "docs/examples" / (SCHEMA + ".json")).read_bytes()
    )
    with zipfile.ZipFile(BytesIO(checked(inputs, expected["archive"]["sha256"]))) as z:
        actual = study(*args, zipfile.Path(z), output)
    if _json(actual) != _json(expected):
        raise ValueError("Replay differs")
    return actual


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in (
        "archive",
        "events",
        "relations",
        "triads",
        "parent",
        "inputs",
        "output",
    ):
        parser.add_argument(field, type=Path)
    print(run(**vars(parser.parse_args()))["archive"])
