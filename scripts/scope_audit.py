"""After-inference joins for diagnostic annotations and untouched first outcomes."""

from collections import Counter
from hashlib import sha256
import json

from diagnose_operands import checked
from diagnose_relations import FIXTURES, _json
from scope_compose import project
from scope_controls import inputs
from scope_bind import trace
from scope_pins import FRESH, SYNTAX, GOLD
from scope_receipts import FIRST
from triad_match import digest

FIELDS = ("focus", "predicate", "baseline", "denominator")


def synthetic():
    def read(key, pin):
        return checked(FIXTURES / f"scope_{key}_v1.json", pin, text=True)

    docs = inputs(read("inputs", FRESH), read("syntax", SYNTAX))
    first = [trace(*case) for case in docs]
    if sha256(_json(first)).hexdigest() != FIRST:
        raise ValueError("First predictions changed")
    development = [project(*case) for case in docs]
    gold = json.loads(read("gold", GOLD))
    records = [
        dict(index=i, first=f, development=d, **g)
        for i, (f, d, g) in enumerate(zip(first, development, gold, strict=True))
    ]
    questions = {r["first"]["question_sha256"] for r in records}
    report = dict(questions=len(questions), answers=len(records))
    for field in ("first", "development"):
        report[field] = dict(
            licensed=len(
                {
                    r[field]["question_sha256"]
                    for r in records
                    if r[field]["query"]["licensed"]
                }
            ),
            outcomes=Counter(r["expected"] + "->" + r[field]["state"] for r in records),
            reasons=Counter(
                r[field]["reason"]
                for r in records
                if r[field]["state"] != r["expected"]
            ),
        )
    report["changes"] = Counter(
        r["first"]["state"] + "->" + r["development"]["state"]
        for r in records
        if r["first"]["state"] != r["development"]["state"]
    )
    return report, records, questions


def _labels(records, annotations):
    result = {}
    lookup = {r["id"]: r for r in records}
    for item in annotations:
        i = item["id"]
        if i in result or i not in lookup or not item["variables"]:
            raise ValueError("Invalid annotation identity")
        n = len(lookup[i]["tokens"])
        for slot in item["variables"]:
            if set(slot) != set(FIELDS) or any(
                x is not None and (type(x) is not int or not 0 <= x < n)
                for x in slot.values()
            ):
                raise ValueError("Invalid token reference")
        result[i] = item["variables"]
    if set(result) != set(lookup):
        raise ValueError("Incomplete annotations")
    return result


def annotated(rows, results, points, syntax, raw):
    targets = {rows[p["index"]]["question"] for p in points if p["residual"]}
    questions = [
        dict(id=i, question=q, tokens=[q[t["start"] : t["end"]] for t in syntax[q]])
        for i, q in enumerate(sorted(targets, key=digest), 1)
    ]
    if questions != json.loads(raw["questions.json"]):
        raise ValueError("Question cohort changed")
    first, second = [
        _labels(questions, json.loads(raw[n + ".json"])) for n in ("alpha", "beta")
    ]
    lookup = {r["question_sha256"]: r for r in results}
    stats = Counter()
    fields = {k: Counter() for k in FIELDS}
    traces = []
    for row in questions:
        i = row["id"]
        p = lookup[digest(row["question"])]
        predicted = p["query"]["slots"]
        a, b = first[i], second[i]
        stats["questions"] += 1
        stats["alpha_variables"] += len(a)
        stats["beta_variables"] += len(b)
        stats["licensed_questions"] += int(p["query"]["licensed"])
        if len(a) != len(b):
            continue
        stats["count_agreed"] += 1
        stats["count_correct"] += int(len(a) == len(predicted))
        for side, (x, y) in enumerate(zip(a, b, strict=True)):
            proposal = predicted[side] if len(predicted) == len(a) else {}
            gold = {k: x[k] for k in FIELDS if x[k] == y[k] and x[k] is not None}
            exact = {k for k in gold if proposal.get(k) == gold[k]}
            unit = p["evidence"][side]["unit_candidate"] if proposal else None
            if unit and x["denominator"] == y["denominator"]:
                stats["unit_candidates"] += 1
                stats["unit_correct"] += int(unit["head"] == x["denominator"])
                stats["unit_spurious"] += int(x["denominator"] is None)
            for k in fields:
                fields[k].update(
                    agreed=int(x[k] == y[k]),
                    nonempty=int(k in gold),
                    proposed=int(k in gold and proposal.get(k) is not None),
                    exact=int(k in exact),
                    spurious=int(
                        x[k] is None and y[k] is None and proposal.get(k) is not None
                    ),
                )
            both = {"focus", "predicate"}
            stats["joint_eligible"] += int(both <= gold.keys())
            stats["joint_exact"] += int(both <= exact)
            stats["roles_with_frames"] += int(
                bool(proposal and p["evidence"][side]["frames"])
            )
            traces.append(
                dict(
                    id=i,
                    side=side,
                    consensus=gold,
                    exact=sorted(exact),
                    question_sha256=p["question_sha256"],
                    action="teacher_review",
                )
            )
    return dict(stats=stats, fields=fields), traces


def history(results, points):
    questions = {r["question_sha256"]: r["query"] for r in results}
    coverage = dict(
        questions=len(questions),
        answers=len(results),
        query_types=Counter(q["kind"] for q in questions.values()),
        licensed=sum(q["licensed"] for q in questions.values()),
        variables=sum(len(q["slots"]) for q in questions.values()),
        multiple=sum(len(q["slots"]) > 1 for q in questions.values()),
        states=Counter(r["state"] for r in results),
        reasons=Counter(r["reason"] for r in results),
    )
    for group in ("all", "residual", "swapped"):
        selected = [p for p in points if group == "all" or p[group]]
        coverage[group] = dict(
            points=len(selected),
            positions=Counter(p["evidence"] for p in selected),
            shared_role=sum(p["shared_role"] for p in selected),
            actions=Counter(p["action"] for p in selected),
            states=Counter(p["answer_state"] for p in selected),
            reasons=Counter(p["reason"] for p in selected),
        )
    paths = [p for r in results for p in r["routes"]]
    coverage["paths"] = dict(
        variables=len(paths),
        source=sum(p["source"] for p in paths),
        answer=sum(p["answer"] for p in paths),
        both=sum(p["answer"] and p["source"] for p in paths),
        same_role_class=sum(bool(p["common_roles"]) for p in paths),
    )
    return coverage
