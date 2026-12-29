"""v15 evidence-only replay. No training, model inference or grading endpoints."""

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict
from hashlib import sha256
from importlib.metadata import version
from io import BytesIO
import json
from pathlib import Path
import zipfile

from capture_path_srl import prompts
from diagnose_operands import checked
from diagnose_relations import BASE, _json
from diagnose_triads import scripts, supplement
from freeze_relations import freeze
from path_captures import _clusters
from path_frames import propbank
from path_inputs import _bundle, _lines
from response_audit import historical, labelled
from response_compare import compare
from response_labels import paired, controls, SYNTAX, CONTROLS
from response_roles import SCHEMA, Document, digest, project
from triad_inputs import load_cohort

V14 = "bf36eb043a76967031fadb185b6d3ecfb44ad363942ba1882959416d72637dce"
PINS = {
    "preflight.json": "8ec1669c221fcadab0485b16522716199db86208576c82be05d86744dd3eb7e9",
    "blind.json": "2f1bdbb13f08fa474984e0ef8874687f47c590916c7eb6023da2651bbb0b8203",
    "alpha.json": "5e78a59f91992f112dbab75beead7020526975557f115608f69207a0ad132ed9",
    "beta.json": "6ae9d8eef31e3771f0a2f919d1833aeb82420b8aa56971a8253e1e8ca913473f",
    "split.json": "2873ef9db907f197459ded87d0ad8b8edba08314dea6087b1ae1789a66c93f82",
    "probes/meta.json": "ccdc61583e24d69b4441f067e4d17fe40883542503a30912d6f4f538ef0fb8b4",
    "probes/observations.json": "732ed10bb9644b98c0abc75656c10904b293d5fa709aa67ac4f33c84e4b9bf0a",
}


def models(data, records, syntax):
    """Reconstruct PropBank spans and clusters from the frozen raw observations."""
    meta = json.loads(data["probes/meta.json"])
    stored = json.loads(data["probes/observations.json"])
    answers = {digest(r["answer"]): r["answer"] for r in records}
    raw = {name: json.loads(data["probes/" + name]) for name in meta["pins"]}
    texts = [answers[key] for key in sorted(answers)]
    if texts != raw["coref/texts.json"]:
        raise ValueError("Unexpected coref inputs")
    clusters = _clusters(texts, raw["coref/out/snapshot.json"]["rows"], syntax)
    requests = prompts(answers, syntax)
    if requests != raw["srl/prompts.json"]:
        raise ValueError("Unexpected SRL inputs")
    outputs = raw["srl/capture.json"]["outputs"]
    groups = defaultdict(list)
    for req, out in zip(requests, outputs, strict=True):
        groups[req["id"]].append((req, out))
    observations = {}
    stats = Counter()
    for key, text in answers.items():
        rr, oo = zip(*groups[key]) if groups[key] else ([], [])
        frames, counts = propbank(Document(text, syntax[text], {}), rr, oo)
        stats.update(counts)
        observations[key] = dict(
            requests=len(rr), frames=list(map(asdict, frames)), clusters=clusters[text]
        )
    if _json(observations) != _json(stored) or stats != meta["counts"]:
        raise ValueError("Capture replay changed")
    return (
        stored,
        dict(
            **stats,
            answers_with_frames=sum(bool(r["frames"]) for r in stored.values()),
            answers_with_clusters=sum(bool(r["clusters"]) for r in stored.values()),
        ),
        meta["metadata"],
    )


def read_inputs(folder):
    inputs = {k: checked(folder / k, h) for k, h in PINS.items()}
    pins = json.loads(inputs["probes/meta.json"])["pins"]
    inputs.update(
        {"probes/" + k: checked(folder / "probes" / k, h) for k, h in pins.items()}
    )
    return inputs


def reconstruct(rows, syntax, sources):
    results = []
    for row in rows:
        q, s, a = (
            Document(row[k], syntax[row[k]], {})
            for k in ("question", "material", "answer")
        )
        trace = project(q, a)
        joined = compare(q, s, a, sources[trace["question_sha256"]], trace)
        results.append(dict(index=row["index"], projection=trace, alignment=joined))
    return results


def split(rows, targets, records, plan):
    items = {(rows[i]["question"], rows[i]["answer"]) for i, _ in targets}
    questions = sorted({digest(q) for q, _ in items})
    if (
        len(targets) != 42
        or len(items) != len(records)
        or len(questions) != 17
        or {(r["question"], r["answer"]) for r in records} != items
        or plan["holdout"] != questions[:5]
    ):
        raise ValueError("Invalid study partition")
    return set(questions[:5])


def verify_initial(before, now):
    """The post-review filter may abstain. It cannot add or rewrite positions."""
    for first, current in zip(before, now, strict=True):
        p = current["projection"]
        initial = dict(p, links=p["locations"])
        del initial["locations"]
        if (
            first["index"] != current["index"]
            or _json(initial) != _json(first["projection"])
            or any(
                link and link != old
                for old, link in zip(p["locations"], p["links"], strict=True)
            )
        ):
            raise ValueError("First-pass evidence changed")


def study(archive, events, relations, triads, folder, output):
    rows, old, _, baseline = load_cohort(archive, events, relations)
    with _bundle(triads, "reading-triad-v1.json", V14, "metadata") as (
        root,
        files,
        receipt,
    ):
        syntax, coverage = supplement(root, rows, old)
        answers = _lines(root, files, "results/answers.jsonl")
        audits = _lines(root, files, "results/audit.jsonl")
        sources = {
            r["question_sha256"]: r
            for r in _lines(root, files, "results/sources.jsonl")
        }
    if (
        scripts() != receipt["metadata"]["scripts"]
        or coverage != receipt["report"]["parser"]
    ):
        raise ValueError("The v14 implementation or syntax changed")
    results = reconstruct(rows, syntax, sources)
    history, targets, points = historical(rows, sources, answers, audits, results)
    for group, counts in history.items():
        prev = receipt["report"]["history"]["points"][group]
        if (
            counts["points"] != prev["points"]
            or counts["previous"] != prev["three_way_positions"]
        ):
            raise ValueError("Earlier baseline not reproduced")
    inputs = read_inputs(folder)
    verify_initial(json.loads(inputs["preflight.json"]), results)
    records = json.loads(inputs["blind.json"])
    hold = split(rows, targets, records, json.loads(inputs["split.json"]))
    gold, agreement = paired(
        records, json.loads(inputs["alpha.json"]), json.loads(inputs["beta.json"])
    )
    observations, model_counts, metadata = models(inputs, records, syntax)
    scores, traces = labelled(rows, targets, results, gold, hold, observations, syntax)
    independent, checks, questions = controls()
    if questions & sources.keys():
        raise ValueError("Control prompt reused")
    report = dict(
        baseline=baseline,
        history=history,
        agreement=agreement,
        independent=independent,
        targets=scores,
        model_counts=model_counts,
        answers_with_location=sum(any(t["projection"]["links"]) for t in results),
    )
    bundles = dict(answers=results, points=points, targets=traces, independent=checks)
    return save(output, inputs, report, metadata, bundles)


def save(output, inputs, report, models, bundles):
    meta = dict(
        schema=SCHEMA,
        first_pass="64faaf7a471a73666b4e3dd5855c0a8554932d36",
        action="teacher_review",
        development_only=True,
        prior_receipt=V14,
        controls=CONTROLS,
        control_syntax=SYNTAX,
        models=models,
        inputs={n: sha256(v).hexdigest() for n, v in inputs.items()},
        packages={
            n: version(n)
            for n in ("scipy", "networkx", "pint", "number-parser", "pydantic")
        },
        scripts=scripts()
        | {
            f.relative_to(BASE.parent).as_posix(): sha256(
                f.read_bytes().replace(b"\r\n", b"\n")
            ).hexdigest()
            for f in [
                *BASE.glob("*response*.py"),
                *BASE.glob("tests/test_response_*.py"),
            ]
        },
    )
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
        file.write_bytes(raw)
        staged[name] = file
    archive = freeze(output / (SCHEMA + ".zip"), staged, meta)
    receipt = dict(metadata=meta, archive=archive, report=report)
    (output / "receipt.json").write_bytes(
        (json.dumps(receipt, sort_keys=True, indent=2) + "\n").encode()
    )
    return receipt


def run(archive, events, relations, triads, inputs, output):
    if inputs.is_dir():
        return study(archive, events, relations, triads, inputs, output)
    expected = json.loads(
        (BASE.parent / "docs/examples/reading-response-v1.json").read_bytes()
    )
    raw = checked(inputs, expected["archive"]["sha256"])
    with zipfile.ZipFile(BytesIO(raw)) as z:
        actual = study(archive, events, relations, triads, zipfile.Path(z), output)
    if _json(actual) != _json(expected):
        raise ValueError("Reproduction mismatch")
    return actual


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "events", "relations", "triads", "inputs", "output"):
        parser.add_argument(name, type=Path)
    print(run(**vars(parser.parse_args()))["archive"])
