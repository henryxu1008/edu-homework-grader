"""Label-side measurement only. No adjudication by model predictions."""

from collections import Counter
from types import SimpleNamespace
import json

from capture_multifact_syntax import load
from diagnose_operands import FIXTURES, checked
from response_roles import Document, project, digest

CONTROLS = "9165e477b19a237db198cec057b7d8aece74e2d2818593624a6977c7d6c08b37"
SYNTAX = "9c71697a8d0d011227533e69b6240cfd63a967ed941e63bd5a57eb19a123786f"
FIELDS = {"number", "owner", "side", "direction", "base", "link", "predicate"}


def _span(text, s):
    return (
        type(s) is list
        and len(s) == 2
        and all(type(i) is int for i in s)
        and 0 <= s[0] < s[1] <= len(text)
        and bool(text[slice(*s)].strip())
    )


def paired(records, left, right):
    agreement = Counter()
    links = Counter()
    gold = {}
    for i, (r, a, b) in enumerate(zip(records, left, right, strict=True), 1):
        if not all(type(x["id"]) is int and x["id"] == i for x in (r, a, b)):
            raise ValueError("Mismatched record order")
        key = (r["question"], r["answer"])
        if key in gold:
            raise ValueError("Repeated item")
        consensus = gold[key] = {}
        for x, y in zip(
            *(sorted(entry["claims"], key=lambda c: c["number"]) for entry in (a, b)),
            strict=True,
        ):
            for c in (x, y):
                if (
                    set(c) != FIELDS
                    or type(c["side"]) is not int
                    or c["side"] not in (0, 1)
                    or c["link"]
                    not in {"explicit", "ellipsis", "reference", "unresolved"}
                    or c["direction"] not in {"none", "up", "down"}
                    or any(not _span(key[1], c[k]) for k in ("owner", "number"))
                    or any(
                        c[k] is not None and not _span(key[1], c[k])
                        for k in ("predicate", "base")
                    )
                ):
                    raise ValueError("Invalid annotation")
            if (
                any(x[k] != y[k] for k in ("number", "side", "owner"))
                or x["side"] in consensus
                or any(old["number"] == x["number"] for old in consensus.values())
            ):
                raise ValueError("Core role requires independent agreement")
            agreement.update(k for k in FIELDS if x[k] == y[k])
            consensus[x["side"]] = {
                k: (x[k] if x[k] == y[k] else None) for k in sorted(FIELDS)
            }
            if x["link"] == y["link"]:
                links[x["link"]] += 1
    return gold, dict(answers=len(gold), agree=dict(agreement), links=dict(links))


def match(gold, link):
    if not link:
        return "abstained"
    if (
        not gold
        or link["side"] != gold["side"]
        or tuple(link["number"]) != tuple(gold["number"])
    ):
        return "mismatch"
    a, b = gold["owner"], link["owner"]
    return "located" if max(a[0], b[0]) < min(a[1], b[1]) else "mismatch"


def controls():
    rows = json.loads(
        checked(FIXTURES / "response_controls_v1.json", CONTROLS, text=True)
    )
    texts = sorted({r[k] for r in rows for k in ("question", "answer")})
    payload = checked(FIXTURES / "response_syntax_v1.json", SYNTAX, text=True)
    syntax = load(SimpleNamespace(read_bytes=lambda: payload), texts, SYNTAX)
    traces = [
        project(*(Document(r[k], syntax[r[k]], {}) for k in ("question", "answer")))
        for r in rows
    ]
    report = {}
    for r, t in zip(rows, traces, strict=True):
        c = report.setdefault(r["case"], Counter())
        c["answers"] += 1
        proposed = {x["side"]: x for x in t["links"] if x}
        gold = {x["side"]: x for x in r["claims"]}
        initial = {x["side"]: x for x in t["locations"] if x}
        c["initial_predicted"] += len(initial)
        c["initial_located"] += sum(
            match(gold.get(k), v) == "located" for k, v in initial.items()
        )
        c["points"] += len(gold)
        c["predicted"] += len(proposed)
        c["located"] += sum(
            match(gold.get(k), v) == "located" for k, v in proposed.items()
        )
        c["exact"] += int(
            proposed.keys() == gold.keys()
            and all(match(gold[k], v) == "located" for k, v in proposed.items())
        )
    return report, traces, {digest(r["question"]) for r in rows}
