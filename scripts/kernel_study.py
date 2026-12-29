"""Score locked projections only. Historical annotations are diagnostic, never model inputs."""

from collections import Counter
from fractions import Fraction
from hashlib import sha256
import json
import re
from types import SimpleNamespace

from capture_multifact_syntax import load
from diagnose_operands import checked
from diagnose_relations import FIXTURES, _json
from edu_grader.reading_quantities import inspect_quantities
from kernel_graph import Document, evaluate
from kernel_views import project
from path_graph import aligned
from triad_match import digest

FRESH = "a7b6458af2461d0e0b6236b14b0d328691383cf90613c2c9ebafb48f1d71646a"
SYNTAX = "8c3144e6d31e1565c5e30f1b26424af0f799a7fb07d1fd696b62164515365154"
FIRST = "a309c7d7828aab362f9921337f3cca03fbf35f213fa4b122f43bfa156158b4c7"
FIELDS = ("predicate", "role", "measure", "base", "sign", "owner", "number")
ROLES = {
    "actor",
    "patient",
    "time",
    "attribute_holder",
    "location",
    "reference",
    "recipient",
    "other",
}


def controls():
    rows = json.loads(checked(FIXTURES / "kernel_fresh_v1.json", FRESH, text=True))
    raw = checked(FIXTURES / "kernel_fresh_syntax_v1.json", SYNTAX, text=True)
    fields = ("question", "source", "answer")
    texts = sorted({r[f] for r in rows for f in fields})
    syntax = load(SimpleNamespace(read_bytes=lambda: raw), texts, SYNTAX)
    items = [tuple(Document(r[f], syntax[r[f]], {}) for f in fields) for r in rows]
    first = [evaluate(*docs) for docs in items]
    if sha256(_json(first)).hexdigest() != FIRST:
        raise ValueError("Frozen first pass differs")
    current = [project(*docs) for docs in items]
    traces = [
        dict(
            index=i,
            expected=r["expected"],
            variant=r["variant"],
            first=a,
            development=b,
        )
        for i, (r, a, b) in enumerate(zip(rows, first, current, strict=True))
    ]
    counts = dict(questions=len({r["question"] for r in rows}), cases=len(rows))
    for key in ("first", "development"):
        counts[key] = dict(
            Counter(r["expected"] + "->" + r[key]["state"] for r in traces)
        )
    counts["changed"] = dict(
        Counter(
            r["first"]["state"] + "->" + r["development"]["state"]
            for r in traces
            if r["first"]["state"] != r["development"]["state"]
        )
    )
    return counts, traces


def labels(records, annotations, syntax):
    docs = {r["id"]: Document(r["answer"], syntax[r["answer"]], {}) for r in records}
    ids = [r["id"] for r in annotations]
    if len(set(ids)) != len(ids) or set(ids) != set(docs) or len(docs) != len(records):
        raise ValueError("Unpaired annotation IDs")
    result = {}
    for row in annotations:
        doc = docs[row["id"]]
        if not row["claims"]:
            raise ValueError("Missing annotations")
        for c in row["claims"]:
            key = row["id"], c["side"]
            if (
                key in result
                or set(c) != {"side", *FIELDS}
                or c["side"] not in (0, 1)
                or c["role"] not in ROLES
                or c["sign"] not in (-1, 0, 1)
            ):
                raise ValueError("Invalid role label")
            for name in ("predicate", "owner", "number", "measure", "base"):
                span = c[name]
                if span is None and name in ("measure", "base"):
                    continue
                if not span or not aligned(doc, span):
                    raise ValueError(f"Unaligned {name} at {key}")
            result[key] = c
    return result


def amr_index(records, observations):
    """Answer-level inventory, deliberately not a span or a role match."""
    if set(observations) != {digest(r["answer"]) for r in records}:
        raise ValueError("AMR input mismatch")
    counts = Counter(answers=len(observations))
    by_answer = {}
    for key, obs in observations.items():
        triples = obs["triples"]
        if not obs["graph"] or not triples:
            raise ValueError("Missing AMR graph")
        concepts = {i: v for i, r, v in triples if r == ":instance"}
        stems = {v[:-3] for v in concepts.values() if re.search(r"-[0-9]{2}$", v)}
        by_answer[key] = stems
        counts.update(
            triples=len(triples),
            with_frame=int(bool(stems)),
            with_quant=int(any(r == ":quant" for _, r, _ in triples)),
            with_arg0_arg1=int(
                any(
                    {":ARG0", ":ARG1"} <= {r for u, r, _ in triples if u == i}
                    for i in concepts
                )
            ),
        )
    return by_answer, counts


def bound_frame(doc, owner, number, triples):
    """Diagnostic only. Require distinct direct arguments of ONE predicate.

    AMR has no certified character offsets. Even a unique pair is a candidate.
    Never assume ARG0 means actor across different PropBank frames.
    """
    heads = [
        t["lemma"].casefold()
        for t in doc.tokens
        if (t["start"], t["end"]) == tuple(owner)
    ]
    raw = doc.literal(number)
    reading = inspect_quantities(raw, raw)
    if len(heads) != 1 or reading.result != "equivalent" or len(reading.actual) != 1:
        return None
    value = Fraction(reading.actual[0].value)
    concepts = {i: v for i, r, v in triples if r == ":instance"}
    quantities = set()
    for i, r, v in triples:
        if r == ":quant":
            try:
                if Fraction(v) == value:
                    quantities.add(i)
            except (ZeroDivisionError, ValueError):
                continue
    pairs = []
    for i, v in concepts.items():
        if not re.search(r"-[0-9]{2}$", v):
            continue
        args = [
            (r, t) for u, r, t in triples if u == i and re.fullmatch(r":ARG[0-9]+", r)
        ]
        for r, x in args:
            for s, y in args:
                if (
                    r != s
                    and x != y
                    and concepts.get(x) == heads[0]
                    and y in quantities
                ):
                    pairs.append(
                        dict(node=i, frame=v, owner_argument=r, quantity_argument=s)
                    )
    return pairs[0] if len(pairs) == 1 else None


def compare(rows, targets, results, records, annotations, syntax, amr):
    left, right = [labels(records, a, syntax) for a in annotations]
    if left.keys() != right.keys():
        raise ValueError("Different annotation scopes")
    inventory, model = amr_index(records, amr)
    lookup = {(r["question"], r["answer"]): r["id"] for r in records}
    if len(lookup) != len(records):
        raise ValueError("Duplicate record")
    audits = []
    seen = set()
    for target in targets:
        i, j = target["index"], target["side"]
        row = rows[i]
        key = lookup[row["question"], row["answer"]], j
        if (i, j) in seen or row["index"] != i or results[i]["index"] != i:
            raise ValueError("Invalid target join")
        seen.add((i, j))
        a, b = left[key], right[key]
        h = next((x for x in results[i]["heads"] if x and x["side"] == j), {})
        ref = {f: a[f] for f in FIELDS if a[f] == b[f] and a[f] not in (None, 0)}
        exact = [f for f in ref if h.get(f) == ref[f]]
        proposed = [f for f in ref if h.get(f) is not None]
        old = bool("predicate" in ref and h.get("governor") == ref["predicate"])
        amr_hit = False
        bound = None
        triples = amr[digest(row["answer"])]["triples"]
        if h:
            doc = Document(row["answer"], syntax[row["answer"]], {})
            bound = bound_frame(doc, h["owner"], h["number"], triples)
        words = []
        if "predicate" in ref:
            tokens = syntax[row["answer"]]
            words = [
                t["lemma"].casefold()
                for t in tokens
                if [t["start"], t["end"]] == ref["predicate"]
            ]
            amr_hit = bool(set(words) & inventory[digest(row["answer"])])
        route = next((p for p in results[i]["paths"] if p["side"] == j), {})
        audits.append(
            dict(
                index=i,
                side=j,
                part=target["part"],
                annotation_id=key[0],
                consensus=ref,
                exact=exact,
                proposed=proposed,
                governor_hit=old,
                amr_frame_anywhere=amr_hit,
                amr_direct=bound,
                amr_direct_hit=bool(bound and bound["frame"][:-3] in words),
                located=bool(h),
                propbank=bool(h.get("propbank")),
                route=route,
                action="teacher_review",
            )
        )
    report = dict(
        annotations=len(left),
        agreement={f: sum(left[k][f] == right[k][f] for k in left) for f in FIELDS},
        amr=model,
    )
    for part in ("all", "development", "held"):
        entries = [r for r in audits if part == "all" or r["part"] == part]
        report[part] = dict(
            points=len(entries),
            located=sum(r["located"] for r in entries),
            propbank=sum(r["propbank"] for r in entries),
            governor_hit=sum(r["governor_hit"] for r in entries),
            amr_frame_anywhere=sum(r["amr_frame_anywhere"] for r in entries),
            amr_direct=sum(bool(r["amr_direct"]) for r in entries),
            amr_direct_hit=sum(r["amr_direct_hit"] for r in entries),
            amr_direct_extra=sum(
                r["amr_direct_hit"] and "predicate" not in r["exact"] for r in entries
            ),
            amr_additional=sum(
                r["amr_frame_anywhere"] and "predicate" not in r["exact"]
                for r in entries
            ),
            joint_eligible=sum(
                {"predicate", "role"} <= r["consensus"].keys() for r in entries
            ),
            joint=sum({"predicate", "role"} <= set(r["exact"]) for r in entries),
            fields={
                f: dict(
                    eligible=sum(f in r["consensus"] for r in entries),
                    proposed=sum(f in r["proposed"] for r in entries),
                    exact=sum(f in r["exact"] for r in entries),
                )
                for f in FIELDS
            },
            paths=path_counts([r["route"] for r in entries]),
        )
    return report, audits


def path_counts(paths):
    return dict(
        sides=len(paths),
        **{
            field: sum(bool(p.get(field)) for p in paths)
            for field in (
                "path_present",
                "response_present",
                "endpoint_predicate",
                "three_predicates",
                "three_roles",
                "question_answer_name",
            )
        },
    )
