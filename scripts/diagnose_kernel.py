"""Replay v16 from pinned offline inputs, without a grader, parser or inference service."""

import argparse
from collections import Counter
from hashlib import sha256
from importlib.metadata import version
from io import BytesIO
import json
from pathlib import Path
import zipfile

from diagnose_operands import checked
from diagnose_relations import BASE, LEXICON, _json
from diagnose_responses import V14
from diagnose_triads import supplement
from freeze_relations import freeze
from kernel_graph import SCHEMA, Document, digest
from kernel_heads import propose
from kernel_paths import audit_routes
from kernel_study import FIRST, FRESH, SYNTAX, compare, controls, path_counts
from kernel_views import project
from path_inputs import _bundle, _lines
from triad_inputs import load_cohort

V15 = "7779df917fc7387a7144abfce94406c932a302ae5c2422aba62b3eef238789d2"
PINS = {
    "alpha.json": "ea6757d1ac40a55dfe6dddb5959ae2a1b5970f43f5efa39cb10396b317e917a4",
    "beta.json": "ad2d3ac80cf9cba099631d18b53a3190e556efbf927707bbc2e83acf281b5225",
    "first.json": FIRST,
    "senses.json": "7c6410ec093c7b0544c1d9f359a31e85c3a1d0b6d1984ca16bbccfc650f0b9e2",
    "amr/observations.json": "2419ff603d661330eb6241bf13f461e4d45a07e6386cbc044b3135c923e82575",
    "amr/metadata.json": "8ac2c28e3124c5d879ab001ff8f50a6f1957a9e41fc7f52a250f3aaa1e723651",
    "amr/parse.py": "d87a5472748916e1dd1ddfa044afc63fc46c8cc9aed29523386c42da3a9cbb57",
    "amr/sources.json": "0e69f111ece6d01b8bc16772440d4f4c5fe6017318d6a5489fc98fed1330ec1f",
    "amr/run.ps1": "e2b9287cbaeb58961077c7c4d31ee694224cd0ad9a943e6ca677484632572e39",
    "amr/README.md": "1b5bae223739127663bf95a2a480a7ccf3d32412ab1a9bc5b55a4f4ced316cdf",
}


def sources(prior):
    for name, pin in prior.items():
        checked(BASE.parent / name, pin, text=True)
    files = [
        *BASE.glob("*kernel*.py"),
        *BASE.glob("tests/test_kernel*.py"),
        *BASE.glob("tests/fixtures/kernel_*_v1.json"),
        BASE / "requirements-reading-kernel.txt",
    ]
    return prior | {
        f.relative_to(BASE.parent).as_posix(): sha256(
            f.read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        for f in files
    }


def reconstruct(rows, syntax, roles, domains, passages, previous, probes):
    results = []
    for row, prior in zip(rows, previous, strict=True):
        if row["index"] != prior["index"]:
            raise ValueError("Changed response order")
        q, s, a = (
            Document(row[k], syntax[row[k]], roles)
            for k in ("question", "material", "answer")
        )
        p = prior["projection"]
        heads = [
            propose(a, p, x, domains, probes.get(digest(a.text)))
            for x in p["links"]
            if x
        ]
        paths = audit_routes(q, s, a, passages[digest(q.text)], p, heads, domains)
        results.append(
            dict(index=row["index"], graph=project(q, s, a), heads=heads, paths=paths)
        )
    return results


def summarize(results):
    graphs = [r["graph"] for r in results]
    return dict(
        answers=len(graphs),
        questions=len({g["question_sha256"] for g in graphs}),
        query_bound=len({g["question_sha256"] for g in graphs if g["question"]}),
        partial_passages=len({g["source_sha256"] for g in graphs if g["source"]}),
        with_source=sum(bool(g["source"]) for g in graphs),
        with_answer=sum(bool(g["answer"]) for g in graphs),
        states=Counter(g["state"] for g in graphs),
        reasons=Counter(g["reason"] for g in graphs),
        actions=Counter(g["action"] for g in graphs),
        heads=sum(bool(h) for r in results for h in r["heads"]),
        paths=path_counts([p for r in results for p in r["paths"]]),
    )


def point_audit(results, labels, prior):
    """Keep answer-level diagnostics separate from point-level attribution."""
    points = []
    for r in results:
        i = r["index"]
        label = labels[i]
        for slot in range(label["points"]):
            points.append(
                dict(
                    index=i,
                    slot=slot,
                    residual=slot in label["residual"],
                    swapped=label["kind"] == "swapped",
                    answer_state=r["graph"]["state"],
                    action="teacher_review",
                )
            )
    for row, previous in zip(points, prior, strict=True):
        if any(row[k] != previous[k] for k in ("index", "slot", "action")):
            raise ValueError("Mismatched prior point")
    return points


def study(archive, events, relations, triads, responses, folder, output):
    rows, old, labels, baseline = load_cohort(archive, events, relations)
    with zipfile.ZipFile(relations) as z:
        roles = json.loads(checked(zipfile.Path(z) / "inputs/combined.json", LEXICON))[
            "roles"
        ]
    with _bundle(triads, "reading-triad-v1.json", V14, "metadata") as (
        root,
        files,
        receipt14,
    ):
        syntax, coverage = supplement(root, rows, old)
        passages = {
            r["question_sha256"]: r
            for r in _lines(root, files, "results/sources.jsonl")
        }
    with _bundle(responses, "reading-response-v1.json", V15, "metadata") as (
        root,
        files,
        receipt,
    ):
        previous = _lines(root, files, "results/answers.jsonl")
        prior_points = _lines(root, files, "results/points.jsonl")
        targets = _lines(root, files, "results/targets.jsonl")
        records = json.loads(checked(root / "blind.json", files["blind.json"]))
        probes = json.loads(
            checked(
                root / "probes/observations.json", files["probes/observations.json"]
            )
        )
    if (
        receipt["metadata"]["prior_receipt"] != V14
        or coverage != receipt14["report"]["parser"]
        or baseline != receipt["report"]["baseline"]
    ):
        raise ValueError("Earlier baseline differs")
    scripts = sources(receipt["metadata"]["scripts"])
    inputs = {k: checked(folder / k, pin) for k, pin in PINS.items()}
    senses = json.loads(inputs["senses.json"])
    results = reconstruct(
        rows, syntax, roles, senses["domains"], passages, previous, probes
    )
    fresh, traces = controls()
    if any(r["first"]["question_sha256"] in passages for r in traces):
        raise ValueError("Reused historical question")
    # Join labels and AMR candidates once all predictions are materialized.
    stats, audits = compare(
        rows,
        targets,
        json.loads(_json(results)),
        records,
        [json.loads(inputs[k + ".json"]) for k in ("alpha", "beta")],
        syntax,
        json.loads(inputs["amr/observations.json"]),
    )
    points = point_audit(results, labels, prior_points)
    history = summarize(results)
    for key, flag in (
        ("all", None),
        ("residual", "residual"),
        ("all_swapped", "swapped"),
    ):
        group = [r for r in points if not flag or r[flag]]
        if len(group) != receipt["report"]["history"][key]["points"]:
            raise ValueError("Point count differs")
        history[key] = dict(
            points=len(group),
            actions=Counter(r["action"] for r in group),
            answer_states=Counter(r["answer_state"] for r in group),
        )
    report = dict(baseline=baseline, history=history, diagnosis=stats, synthetic=fresh)
    meta = dict(
        schema=SCHEMA,
        first_pass="1cdbb8db8649d7b2ad72367a118fd6d66efdc0e2",
        action="teacher_review",
        development_only=True,
        prior_receipt=V15,
        inputs=PINS,
        synthetic=FRESH,
        synthetic_syntax=SYNTAX,
        scripts=scripts,
        wordnet=senses["wordnet"],
        packages={
            n: version(n)
            for n in (
                "scipy",
                "networkx",
                "pint",
                "number-parser",
                "pydantic",
                "lemminflect",
            )
        },
    )
    return save(
        output,
        inputs,
        report,
        meta,
        dict(answers=results, points=points, targets=audits, synthetic=traces),
    )


def save(output, inputs, report, meta, bundles):
    output.mkdir(parents=True, exist_ok=False)
    members = (
        inputs
        | {"report.json": _json(report)}
        | {
            "results/" + name + ".jsonl": b"".join(map(_json, items))
            for name, items in bundles.items()
        }
    )
    staged = {}
    for name, raw in members.items():
        file = output / name
        file.parent.mkdir(parents=True, exist_ok=True)
        with file.open("xb") as stream:
            stream.write(raw)
        staged[name] = file
    archive = freeze(output / (SCHEMA + ".zip"), staged, meta)
    receipt = dict(metadata=meta, archive=archive, report=report)
    (output / "receipt.json").write_bytes(
        (json.dumps(receipt, sort_keys=True, indent=2) + "\n").encode()
    )
    return receipt


def run(archive, events, relations, triads, responses, inputs, output):
    args = (archive, events, relations, triads, responses)
    if inputs.is_dir():
        return study(*args, inputs, output)
    expected = json.loads(
        (BASE.parent / "docs/examples" / (SCHEMA + ".json")).read_bytes()
    )
    raw = checked(inputs, expected["archive"]["sha256"])
    with zipfile.ZipFile(BytesIO(raw)) as z:
        actual = study(*args, zipfile.Path(z), output)
    if _json(actual) != _json(expected):
        raise ValueError("Reproduction mismatch")
    return actual


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in (
        "archive",
        "events",
        "relations",
        "triads",
        "responses",
        "inputs",
        "output",
    ):
        parser.add_argument(name, type=Path)
    print(run(**vars(parser.parse_args()))["archive"])
