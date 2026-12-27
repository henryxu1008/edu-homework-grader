"""Offline development replay. No inference endpoints and no grade writes."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
from fractions import Fraction
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path

from capture_multifact_syntax import load
from diagnose_multifacts import _targets, code_digests
from freeze_relations import freeze
from relation_archive import load_history, RECEIPT
from relation_frames import encode
from relation_math import Fact, SCHEMA_VERSION, compare
from relation_paths import Document, link
from relation_proof import verify

BASE = Path(__file__).resolve().parent
FIXTURES = BASE / "tests" / "fixtures"
PUBLIC = {
    "reading_relations_v1.json": "373461396e0b6a16ef066c16902a0a0e1daaecc9fa2a6d5a2b6e911b382ccd61",
    "reading_relations_syntax_v1.json": "7b9a98b7a308bdff102b120d5b1baddf384bed0cabff9be2175d874fffdbd50e",
    "reading_relation_lexicon_v1.json": "e17cf6dd348e55680e1186c31ae1b7443651656a79db44059aacc8bcb3c72302",
    "reading_relation_answers_v1.json": "a4c07fe212e245ade6d98a6d2114f22edb7391cfbc47784a3951f9e5b97aa192",
    "reading_relation_answer_syntax_v1.json": "cac73b2a562a063374c41058e9166e07436d6d0b16e7a48127fa6cf64e3ca651",
}
FULL = "d7abfbdaf2697c302fa2a8af3ad0a0b842f3c48f8ee24971e545600156c32e0b"
LEXICON = "c347a513298d21b95ef5038b25bcebee2b41b4c842c434ae255c01da668a13dc"


def _digest(raw):
    return sha256(raw).hexdigest()


def _public(name):
    raw = (FIXTURES / name).read_bytes().replace(b"\r\n", b"\n")
    if _digest(raw) != PUBLIC[name]:
        raise ValueError("Changed synthetic snapshot: " + name)
    return json.loads(raw)


def _matrix(rows):
    counts = Counter()
    for row in rows:
        actual = row["decision"]["state"]
        expected = row["expected"]
        counts["total"] += 1
        counts["exact"] += int(actual == expected and row.get("path_exact", True))
        counts["expected_" + expected] += 1
        wrong_path = actual == "linked" and not row["path_exact"]
        counts["wrong_path"] += int(wrong_path)
        counts["false_support"] += int(
            actual in {"linked", "supported"} and (actual != expected or wrong_path)
        )
        counts["false_conflict"] += int(actual == "conflict" and expected != actual)
    return dict(counts)


def synthetic():
    controls = _public("reading_relations_v1.json")
    answers = _public("reading_relation_answers_v1.json")
    roles = _public("reading_relation_lexicon_v1.json")["roles"]
    passages = {p["id"]: p for p in controls["passages"]}
    syntax = {}
    for name, texts in (
        (
            "reading_relations_syntax_v1.json",
            {t for p in passages.values() for t in p["lines"]},
        ),
        (
            "reading_relation_answer_syntax_v1.json",
            {t[key] for t in answers for key in ("question", "answer")},
        ),
    ):
        syntax.update(load(FIXTURES / name, sorted(texts), PUBLIC[name]))

    def doc(text):
        return Document(text, syntax[text], roles)

    traces = {"relations": [], "verbnet": [], "combined": [], "end_to_end": []}
    for r in controls["algebra"]:
        verdict = compare(Fact(**r["left"]), Fact(**r["right"]))
        traces["relations"].append(
            dict(id=r["id"], expected=r["state"], decision={"state": verdict})
        )
    for mode in ("verbnet", "combined"):
        for p in passages.values():
            result = link(
                [doc(t) for t in p["lines"]],
                p["owner"],
                p["anchor"],
                lexical=mode == "combined",
            )
            path = [e.line for e in result.path] if result else []
            traces[mode].append(
                dict(
                    id=p["id"],
                    expected=p["state"],
                    path_exact=path == p["path"],
                    decision=dict(
                        state="linked" if result else "insufficient",
                        proof=asdict(result) if result else None,
                    ),
                )
            )
    for answer in answers:
        p = passages[answer["passage"]]
        result = verify(
            doc(answer["question"]),
            [doc(t) for t in p["lines"]],
            doc(answer["answer"]),
            p["owner"],
            [p["lines"][i] for i in answer["citations"]],
            answer["answer_quote"],
            answer["left"],
            answer["right"],
        )
        traces["end_to_end"].append(
            dict(id=answer["id"], expected=answer["state"], decision=result)
        )
    return {k: _matrix(v) for k, v in traces.items()}, traces


def historical(syntax, history, full, roles):
    counts = {name: Counter() for name in ("residual", "swapped", "other")}
    traces = []
    cuts = Counter()
    for row, baseline, left, right, prior, paired in history:
        source = Document(row["material"], full[row["material"]], roles)
        question = Document(row["question"], syntax[row["question"]], roles)
        answer = Document(row["answer"], syntax[row["answer"]], roles)
        targets = _targets(row)
        decisions = []
        for i, t in enumerate(targets):

            def check(citations, original, response, owner):
                return verify(
                    question,
                    [source],
                    answer,
                    owner,
                    citations,
                    t.answer_quote,
                    original,
                    response,
                )

            outcome = check(t.citations, left[i], right[i], t.owner)
            # Keep transfer evidence, rubric prerequisites and labels separate.
            gates = paired[i]
            candidate = (
                outcome["state"] == "supported"
                and t.eligible
                and gates.get("independent_quantity") is True
            )
            if baseline["kind"] == "swapped":
                group = "swapped"
            elif str(i) in baseline["blocked"] and prior[i]["previous"] != "supported":
                group = "residual"
            else:
                group = "other"
            c = counts[group]
            c["points"] += 1
            c["blocked"] += int(str(i) in baseline["blocked"])
            c["previous_agreement"] += int(gates.get("equal_value", False))
            c["previous_independent_quantity"] += int(
                gates.get("independent_quantity", False)
            )
            c["state_" + outcome["state"]] += 1
            c["reason_" + outcome["reason"]] += 1
            c["candidates"] += int(candidate)
            decisions.append(dict(group=group, candidate=candidate, **outcome))
            if not candidate:
                continue
            # Change one input at a time without recalculating labels.
            variants = []
            for edge in outcome["source"]["path"]:
                missing = source.literal(edge["sentence"])
                variants.append(
                    (
                        "drop_line",
                        check(
                            [q for q in t.citations if q != missing],
                            left[i],
                            right[i],
                            t.owner,
                        ),
                    )
                )
            for other in targets:
                if other.owner and other.owner != t.owner:
                    variants.append(
                        (
                            "swap_owner",
                            check(
                                t.citations,
                                [other.owner, *left[i][1:]],
                                [other.owner, *right[i][1:]],
                                other.owner,
                            ),
                        )
                    )
            wrong = str(Fraction(left[i][-1]) + 1)
            variants.append(
                (
                    "same_wrong",
                    check(
                        t.citations,
                        [*left[i][:-1], wrong],
                        [*right[i][:-1], wrong],
                        t.owner,
                    ),
                )
            )
            decisions[-1]["controls"] = []
            for kind, variant in variants:
                cuts[kind] += 1
                cuts["false_support"] += int(variant["state"] == "supported")
                cuts["false_conflict"] += int(variant["state"] == "conflict")
                decisions[-1]["controls"].append(
                    [kind, variant["state"], variant["reason"]]
                )
        traces.append(dict(index=row["index"], decisions=decisions))
    return dict(
        groups=counts,
        controls=cuts,
        answers=len(history),
        sources=len(full),
        candidate_answers=sum(
            any(d["candidate"] and d["group"] == "residual" for d in r["decisions"])
            for r in traces
        ),
    ), traces


def _json(row):
    return (
        json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        + "\n"
    ).encode()


def _sources():
    files = code_digests()
    for pattern in ("*relation*.py", "*event*.py", "tests/test_relation*.py"):
        for p in BASE.glob(pattern):
            files[p.relative_to(BASE.parent).as_posix()] = _digest(
                p.read_bytes().replace(b"\r\n", b"\n")
            )
    return files


def run(archive: Path, events: Path, full: Path, lexicon: Path, output: Path):
    synthetic_report, projected = synthetic()
    syntax, history = load_history(archive, events)
    materials = sorted({r[0]["material"] for r in history})
    parsed = load(full, materials, FULL)
    raw = lexicon.read_bytes()
    if _digest(raw) != LEXICON:
        raise ValueError("Changed VerbNet / WordNet projection")
    roles = json.loads(raw)["roles"]
    public = _public("reading_relations_syntax_v1.json")["documents"]
    if _digest(encode(roles, public)) != PUBLIC["reading_relation_lexicon_v1.json"]:
        raise ValueError("Synthetic lexicon diverged from the historical one")
    summary, rows = historical(syntax, history, parsed, roles)
    prior = json.loads(RECEIPT.read_bytes())["archive"]
    metadata = dict(
        schema_version="reading-relations-study-v1",
        fact_schema=SCHEMA_VERSION,
        development_only=True,
        v8_sha256=prior["v8_sha256"],
        v11_sha256=prior["sha256"],
        full_syntax_sha256=FULL,
        lexicon_sha256=LEXICON,
        fixtures=PUBLIC,
        code=_sources(),
        packages={
            p: version(p)
            for p in ("networkx", "pint", "number-parser", "scipy", "pydantic")
        },
    )
    output.mkdir(parents=True, exist_ok=False)
    files = {"inputs/full.json": full, "inputs/combined.json": lexicon}
    for name, contents in {
        "history.jsonl": b"".join(_json(d) for d in rows),
        "synthetic.json": _json(projected),
        "report.json": _json(dict(synthetic=synthetic_report, historical=summary)),
    }.items():
        path = output / name
        with path.open("xb") as stream:
            stream.write(contents)
        files["results/" + name] = path
    bundle = output / "reading-relations-v1.zip"
    record = freeze(bundle, files, metadata)
    receipt = dict(
        archive=record,
        study=metadata,
        synthetic=synthetic_report,
        historical=summary,
        files={name: _digest(path.read_bytes()) for name, path in files.items()},
    )
    with (output / "receipt.json").open("xb") as stream:
        stream.write((json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode())
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("archive", "events", "full", "lexicon", "output"):
        parser.add_argument(field, type=Path)
    results = run(**vars(parser.parse_args()))
    print(
        json.dumps(
            {k: results[k] for k in ("archive", "historical", "synthetic")}, indent=2
        )
    )
