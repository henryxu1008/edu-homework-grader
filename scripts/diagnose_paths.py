"""Replay frozen English entity paths. No model loading or grading."""

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import zipfile

from diagnose_multifacts import code_digests
from diagnose_operands import V12, checked
from diagnose_relations import BASE, FULL, _json
from freeze_relations import freeze
from operand_evidence import AXES
from path_annotations import PINS as LABELS, load_annotations
from path_audit import evaluate, gaps, historical, perturb
from path_captures import PINS as MODELS, load_captures
from path_facts import SCHEMA, SourceFact, facts, rebind
from path_frames import dependency, propbank
from path_inputs import PILOT, load_inputs
from relation_paths import Document

VERSION = "reading-paths-v1"
INPUTS = {
    **LABELS,
    **MODELS,
    "gold.json": "1a0fbfa41b298c466107ad7dd391a455bb99a9ba026d83e25fb9dc4a3100a5b1",
}


def _predict(docs, owners, syntax, requests, outputs, clusters):
    """Blind to all answer rows, prior extractions, expected paths and quantities."""
    raw = defaultdict(list)
    for req, output in zip(requests, outputs, strict=True):
        raw[req["id"]].append((req, output))
    predictions = defaultdict(dict)
    sources = defaultdict(dict)
    roles = []
    stats = Counter()
    probes = Counter()
    for key, material in sorted(docs.items()):
        text = material["text"]
        doc = Document(text, syntax[text], {})
        model, counts = propbank(doc, *zip(*raw[key], strict=True))
        stats.update(counts)
        deps = list(dependency(doc))
        base = [f for f in deps if f.origin == "syntax"]
        combined = deps + model
        roles.append(dict(id=key, frames=list(map(asdict, combined))))
        mentions = clusters[text]
        for mode, frames, links in (
            ("syntax", base, []),
            ("enhanced", deps, []),
            ("srl", model, []),
            ("srl_coref", model, mentions),
            ("enhanced_coref", deps, mentions),
            ("joined", combined, []),
            ("combined", combined, mentions),
        ):
            sources[mode][key] = frames
            inputs = material["question"], doc, owners[key], frames, links
            pair = facts(*inputs)
            if mode == "combined":
                rebind(pair, *inputs)
            for row in pair:
                predictions[mode][key, row["slot"]] = row
        probes.update(perturb(doc, owners[key], combined, mentions))
    return predictions, sources, roles, stats, probes


def _scripts():
    files = [
        BASE / "diagnose_paths.py",
        BASE / "capture_path_srl.py",
        *BASE.glob("*event*.py"),
        *BASE.glob("path_*.py"),
        *BASE.glob("*operand*.py"),
        *BASE.glob("*relation*.py"),
        *BASE.glob("tests/test_path_*.py"),
    ]
    return code_digests() | {
        f.relative_to(BASE.parent).as_posix(): sha256(
            f.read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        for f in files
    }


def study(archive, events, relations, pilot, folder, output):
    docs, gold, agreement = load_annotations(folder)
    syntax, owners, history = load_inputs(archive, events, relations, pilot, docs)
    materials = {k: d["text"] for k, d in docs.items()}
    requests, outputs, clusters, models = load_captures(folder, materials, syntax)
    predictions, frames, roles, stats, probes = _predict(
        docs, owners, syntax, requests, outputs, clusters
    )
    results = {}
    traces = []
    judgments = {}
    for mode, records in predictions.items():
        results[mode], judgments[mode] = evaluate(records, frames[mode], gold)
        if mode == "combined":
            results[mode].update(
                gaps(
                    docs, syntax, owners, frames[mode], clusters, gold, judgments[mode]
                )
            )
        for (key, slot), record in sorted(records.items()):
            traces.append(
                dict(mode=mode, id=key, fact=record, audit=judgments[mode][key, slot])
            )
    historical_counts, points = historical(
        history, docs, predictions["combined"], judgments["combined"]
    )
    report = dict(
        documents=len(docs),
        sentences=sum(len(d["lines"]) for d in docs.values()),
        agreement=agreement,
        srl=stats,
        experiments=results,
        perturbations=probes,
        historical=historical_counts,
    )
    metadata = dict(
        version=VERSION,
        fact_schema=SCHEMA,
        development_only=True,
        action="teacher_review",
        pilot_receipt=PILOT,
        v12_receipt=V12,
        syntax=FULL,
        axes=AXES,
        inputs=INPUTS,
        models=models,
        scripts=_scripts(),
        packages={
            p: version(p)
            for p in ("networkx", "pydantic", "pint", "number-parser", "scipy")
        },
    )
    # Recheck every input on staging rather than silently republishing an
    # altered capture or including arbitrary files from a private directory.
    staged = {name: checked(folder / name, h) for name, h in INPUTS.items()}
    staged["report.json"] = _json(report)
    staged["schema.json"] = _json(SourceFact.model_json_schema())
    for name, rows in (("frames", roles), ("paths", traces), ("history", points)):
        staged["results/" + name + ".jsonl"] = b"".join(map(_json, rows))
    output.mkdir(parents=True, exist_ok=False)
    members = {}
    for name, data in staged.items():
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        members[name] = path
    bundle = freeze(output / (VERSION + ".zip"), members, metadata)
    receipt = dict(archive=bundle, metadata=metadata, report=report)
    (output / "receipt.json").write_bytes(
        (json.dumps(receipt, sort_keys=True, indent=2) + "\n").encode()
    )
    return receipt


def run(archive, events, relations, pilot, inputs, output):
    if inputs.is_dir():
        return study(archive, events, relations, pilot, inputs, output)
    with zipfile.ZipFile(inputs) as z:
        if len(z.namelist()) != len(set(z.namelist())):
            raise ValueError("Duplicate ZIP entry")
        return study(archive, events, relations, pilot, zipfile.Path(z), output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("archive", "events", "relations", "pilot", "inputs", "output"):
        parser.add_argument(field, type=Path)
    receipt = run(**vars(parser.parse_args()))
    print(json.dumps(receipt["report"], sort_keys=True, indent=2))
