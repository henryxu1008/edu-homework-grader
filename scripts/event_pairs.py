"""Post-hoc diagnostics on two independent, question-conditioned quantity extractions.

Model agreement is an observation, not a grade. Separation of the two requests
prevents copying facts from the reference into a student's missing answer.
"""

from __future__ import annotations

from collections import Counter
from fractions import Fraction
from hashlib import sha256
import json
import re

from capture_event_pairs import DIGEST, decode, document, inputs
from diagnose_multifacts import _targets
from event_evidence import bind, locate
from edu_grader.reading_quantities import inspect_quantities

OPS = {"count", "measure", "rate", "ratio", "delta", "identifier"}


def number(value):
    if not re.fullmatch(r"[+-]?\d{1,16}(?:/\d{1,16}|\.\d{1,16})?", value):
        return None
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError):
        return None


def _canonical(s):
    return " ".join(s.casefold().split())


def _distinct(document, points):
    """A number span cannot serve as evidence for different slots."""
    evidence = [
        b.spans[2] if (b := bind(document, ("", "", p[1], "", ""))) else None
        for p in points
    ]
    for i, (participant, *_) in enumerate(points):
        span = evidence[i]
        if not span or (len(points) > 1 and not participant):
            yield False
            continue
        owner = locate(document, participant) if participant else None
        if participant and not owner:
            yield False
            continue
        yield not any(
            j != i and other and max(span[0], other[0]) < min(span[1], other[1])
            for j, other in enumerate(evidence)
        )


def _covered(point, quotes):
    return all(
        not field or any(locate(q, field) for q in quotes) for field in point[:2]
    )


def compare(question, material, answer, targets, left, right):
    """Never match by numeric equality across slots."""
    if len(left) != len(targets) or len(right) != len(targets):
        return [dict(state="missing") for _ in targets]
    rows = []
    for target, source, student, source_ok, answer_ok in zip(
        targets,
        left,
        right,
        _distinct(material, left),
        _distinct(answer, right),
        strict=True,
    ):
        a, b = number(source[5]), number(student[5])
        out = dict(state="unknown")
        rows.append(out)
        if a is None or b is None or source[2] not in OPS or student[2] not in OPS:
            continue
        out.update(equal_value=a == b)
        if a == b:
            out["differences"] = [
                name
                for idx, name in enumerate(("operation", "unit", "base"), start=2)
                if _canonical(source[idx]) != _canonical(student[idx])
            ]
        if not source[3].strip() or tuple(map(_canonical, source[2:5])) != tuple(
            map(_canonical, student[2:5])
        ):
            out["state"] = "different_role"
            continue
        if source[2] in {"rate", "ratio", "delta"} and not locate(question, source[4]):
            continue
        out["state"] = "same" if a == b else "different_value"
        if not source_ok or not answer_ok:
            continue
        out["anchored"] = True
        # Identity is independent of numbers. Missing or paraphrased owners
        # need a separate linked proof before nominal matches are trusted.
        if len(targets) > 1 and (
            not target.owner.strip()
            or any(
                _canonical(p[0]) != _canonical(target.owner) for p in (source, student)
            )
        ):
            continue
        if len(targets) == 1 and any(
            _canonical(p[0]) != _canonical(target.owner)
            for p in (source, student)
            if p[0]
        ):
            continue
        if not (
            _covered(source, target.citations)
            and _covered(student, (target.answer_quote or "",))
        ):
            continue
        out["cited"] = True
        # Check literal evidence using the existing numerical engine. The
        # generated rational is never sent to the numerical checker as evidence.
        if (
            target.eligible
            and a == b
            and all(
                inspect_quantities(target.reference, x).result == "equivalent"
                for x in (source[1], student[1], target.answer_quote or "")
            )
        ):
            out["independent_quantity"] = True
    return rows


def measure(cases, capture, baseline):
    requests = inputs(cases)
    if sha256(requests).hexdigest() != DIGEST or capture["input_sha256"] != DIGEST:
        raise ValueError("Unexpected question bundle")
    data = {}
    for key, row in zip(json.loads(requests), capture["rows"], strict=True):
        if key != row["text"]:
            raise ValueError("Unpaired role capture")
        if row["status"] != "ok":
            data[key] = []
            continue
        observed = decode(row["raw"])["events"]
        if row["events"] != observed or len(observed) != len(json.loads(key)["slots"]):
            raise ValueError("Inconsistent local response")
        data[key] = observed
    totals = {k: Counter() for k in ("residual", "swapped", "other")}
    trace = []
    prior = {r["index"]: r["decisions"] for r in baseline}
    for row, b in cases:
        decisions = compare(
            row["question"],
            row["material"],
            row["answer"],
            _targets(row),
            data[document(row, "material")],
            data[document(row, "answer")],
        )
        trace.append(dict(index=b["index"], decisions=decisions))
        for i, d in enumerate(decisions):
            if b["kind"] == "swapped":
                name = "swapped"
            elif (
                str(i) in b["blocked"]
                and prior[b["index"]][i]["previous"] != "supported"
            ):
                name = "residual"
            else:
                name = "other"
            c = totals[name]
            c["points"] += 1
            c[d["state"]] += 1
            c["equal_value"] += int(d.get("equal_value", False))
            for field in d.get("differences", []):
                c["unequal_" + field] += 1
            c["quantity_with_prior_path"] += int(
                d.get("independent_quantity", False)
                and bool(prior[b["index"]][i]["path"])
            )
            for check in ("anchored", "cited", "independent_quantity"):
                c[check + "_agreement"] += int(
                    d["state"] == "same" and d.get(check, False)
                )
            c["anchored_difference"] += int(
                d["state"] == "different_value" and d.get("anchored", False)
            )
    if totals["residual"]["points"] != 101 or totals["swapped"]["points"] != 72:
        raise ValueError("Unexpected role comparison cohort")
    return {k: dict(v) for k, v in totals.items()}, trace
