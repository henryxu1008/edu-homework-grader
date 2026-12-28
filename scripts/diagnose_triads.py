"""Deterministic v14 development replay. Does not call a model or write grades."""

import argparse
from hashlib import sha256
from importlib.metadata import version
from io import BytesIO
import json
from pathlib import Path
import zipfile

from capture_multifact_syntax import load
from capture_triad_links import CAPTURE_SHA256, load_links, metadata
from diagnose_operands import checked
from diagnose_paths import _scripts
from diagnose_relations import BASE, LEXICON, FULL, _json
from freeze_relations import freeze
from isolate_retrieval import ORIGINAL
from path_annotations import load_annotations
from path_captures import load_captures
from path_inputs import load_inputs
from relation_paths import Document
from triad_audit import evaluate
from triad_inputs import TEXTS, load_cohort, syntax_coverage
from triad_match import SCHEMA, prepare, project
from triad_routes import complete_roles
from triad_study import captures, study

VERSION = "reading-triad-v1"
ISOLATED = "7c6b588541b8589ee3e7dd8e3173c7958cec0687243f5c78fd62a6b7176ab02f"
SYNTAX = "99b35291404745c9cf6abbe53e56b37546f84a7b393b257386959b48cf66793c"
PINS = {
    "missing.json": "6b91fdc2dd3196982e045026ed5ece36e7b2fbac53236ccc3afaae8a95c75367",
    "syntax.json": SYNTAX,
    "lexicon-v2.json": "97fa2ff38b9e12607ce226c414c72b12fc044c84b0d7838edf9f142fd7358f0c",
    "model/texts.json": "479597e577a0020ddef78a7a7a51c2af08e5613c82a5200498cd70d3e1a6fe65",
    "model/links.json": CAPTURE_SHA256,
}


def supplement(folder, rows, syntax):
    missing = sorted({r[k] for r in rows for k in TEXTS if r[k] not in syntax})
    if json.loads(checked(folder / "missing.json", PINS["missing.json"])) != missing:
        raise ValueError("Unexpected parser inputs")
    extra = load(folder / "syntax.json", missing, SYNTAX)
    complete = syntax | extra
    counts = syntax_coverage(rows, complete)
    if set(counts.values()) != {len(rows)} or len(complete) != len(syntax) + len(extra):
        raise ValueError("Incomplete or overlapping supplemental syntax")
    return complete, dict(
        existing=len(syntax), supplemental=len(extra), coverage=counts
    )


def _inference(rows, syntax, roles, contexts, lexicon, verbs):
    references = {}
    cache = {}
    answers = []
    for row in rows:
        q, s, a = (row[k] for k in TEXTS)
        if q not in cache:
            question = Document(q, syntax[q], roles)
            source = Document(s, syntax[s], roles)
            model, clusters, links = contexts.get(s, ([], [], ()))
            frames = list(complete_roles(source)) + model
            prepared = prepare(question, source, frames, clusters, lexicon, links)
            cache[q] = (question, source, prepared)
            references[q] = prepared[0]
        query, source, prepared = cache[q]
        if source.text != s:
            raise ValueError("Repeated question with conflicting source")
        response = project(
            query, source, prepared, Document(a, syntax[a], roles), verbs
        )
        answers.append(dict(index=row["index"], **response))
    return references, answers


def scripts():
    files = [
        *BASE.glob("*triad*.py"),
        *BASE.glob("tests/*triad*.py"),
        BASE / "isolate_retrieval.py",
        BASE / "summarize_reading_semantics.py",
        BASE / "verify_reading_semantics.py",
    ]
    return _scripts() | {
        f.relative_to(BASE.parent).as_posix(): sha256(
            f.read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        for f in files
    }


def run_study(archive, events, relations, pilot, paths, folder, output):
    prior = BASE.parent / "docs/examples"
    v13 = json.loads(
        checked(prior / "reading-entity-paths-v1.json", ORIGINAL, text=True)
    )
    checked(prior / "reading-retrieval-isolation-v1.json", ISOLATED, text=True)
    rows, old, audit, baseline = load_cohort(archive, events, relations)
    syntax, parser = supplement(folder, rows, old)
    with zipfile.ZipFile(BytesIO(checked(paths, v13["archive"]["sha256"]))) as z:
        root = zipfile.Path(z)
        docs, gold, agreement = load_annotations(root)
        material = {k: d["text"] for k, d in docs.items()}
        subset, owners, _ = load_inputs(archive, events, relations, pilot, docs)
        if (
            any(syntax[t] != ts for t, ts in subset.items())
            or agreement != v13["report"]["agreement"]
        ):
            raise ValueError("Inconsistent v13 inputs")
        requests, outputs, clusters, _ = load_captures(root, material, subset)
    with zipfile.ZipFile(relations) as z:
        roles = json.loads(checked(zipfile.Path(z) / "inputs/combined.json", LEXICON))[
            "roles"
        ]
    lex = json.loads(checked(folder / "lexicon-v2.json", PINS["lexicon-v2.json"]))
    if lex["vocabulary_sha256"] != FULL:
        raise ValueError("Lexicon extracted from different text")
    lexicon = {(a, b) for a, b, _ in lex["pairs"]}
    if (
        json.loads(checked(folder / "model/texts.json", PINS["model/texts.json"]))
        != material
    ):
        raise ValueError("Wrong GLiNER2 input")
    model_links = load_links(folder / "model/links.json", material)
    contexts = captures(material, syntax, requests, outputs, clusters, model_links)
    # Project all three texts without a reference answer, historical slot,
    # expected value, path annotation, model verdict or official subject.
    references, answers = _inference(
        rows, syntax, roles, contexts, lexicon, lex["verbs"]
    )
    full, decisions = evaluate(rows, syntax, audit, references, answers)
    paths_report, witnesses, frames = study(
        docs, syntax, owners, contexts, lexicon, gold
    )
    if (
        paths_report["experiments"]["v13"]["counts"]
        != v13["report"]["experiments"]["combined"]["counts"]
    ):
        raise ValueError("Frozen control did not reproduce")
    report = dict(previous=baseline, parser=parser, paths=paths_report, history=full)
    meta = dict(
        version=VERSION,
        schema=SCHEMA,
        development_only=True,
        action="teacher_review",
        prior_receipt=ORIGINAL,
        isolated_receipt=ISOLATED,
        model=metadata(material),
        inputs=PINS,
        scripts=scripts(),
        packages={
            p: version(p)
            for p in ("networkx", "pydantic", "number-parser", "pint", "scipy")
        },
    )
    members = {k: checked(folder / k, v) for k, v in PINS.items()}
    members["report.json"] = _json(report)
    for name, values in (
        ("paths", witnesses),
        ("frames", frames),
        ("sources", references.values()),
        ("answers", answers),
        ("audit", decisions),
    ):
        members["results/" + name + ".jsonl"] = b"".join(map(_json, values))
    output.mkdir(parents=True, exist_ok=False)
    staged = {}
    for name, payload in members.items():
        f = output / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(payload)
        staged[name] = f
    bundle = freeze(output / (VERSION + ".zip"), staged, meta)
    receipt = dict(archive=bundle, metadata=meta, report=report)
    (output / "receipt.json").write_bytes(
        (json.dumps(receipt, sort_keys=True, indent=2) + "\n").encode()
    )
    return receipt


def run(archive, events, relations, pilot, paths, inputs, output):
    if inputs.is_dir():
        return run_study(archive, events, relations, pilot, paths, inputs, output)
    with zipfile.ZipFile(inputs) as z:
        if len(z.namelist()) != len(set(z.namelist())):
            raise ValueError("Duplicate replay file")
        return run_study(
            archive, events, relations, pilot, paths, zipfile.Path(z), output
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for field in (
        "archive",
        "events",
        "relations",
        "pilot",
        "paths",
        "inputs",
        "output",
    ):
        p.add_argument(field, type=Path)
    print(run(**vars(p.parse_args()))["archive"])
