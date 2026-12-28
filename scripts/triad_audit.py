"""Evaluate only after projecting every answer. Never substitute a review trace for a grade."""

from collections import Counter, defaultdict

from edu_grader.reading_assignment import assign
from path_graph import owner_terms
from relation_paths import Document
from triad_match import digest


def mapping(query, targets, subjects):
    """Only map two slots using distinct identities. No ordinal fallback on a pair."""
    if len(subjects) == 1:
        if (
            len(targets) == 1
            and subjects[0]
            and query.literal(targets[0]["focus"]).casefold() == subjects[0].casefold()
        ):
            return [0], "literal"
        return [None], "unresolved"
    if len(targets) != len(subjects) or len(targets) != 2 or not all(subjects):
        return [None] * len(subjects), "unresolved"
    proposed = [query.literal(t["focus"]) for t in targets]
    lhs = owner_terms(query, subjects)
    rhs = owner_terms(query, proposed)
    scores = [[int(bool(a & b)) for b in rhs] for a in lhs]
    if not all(sum(row) == 1 for row in scores):
        return [None, None], "unresolved"
    mates = [m.index for m in assign(scores)]
    if None in mates:
        return [None, None], "unresolved"
    exact = all(subjects[j] == proposed[m] for j, m in enumerate(mates))
    return mates, ("literal" if exact else "overlap")


def _masks(a, j):
    yield "all"
    if j in a["expected"]:
        yield "expected"
    if not a["expected"]:
        yield "zero"
    if a["kind"] == "swapped":
        yield "all_swapped"
    for name in (
        "original_blocked",
        "v9_blocked",
        "v11_residual",
        "residual",
        "candidates",
        "swapped",
    ):
        if j in a[name]:
            yield name
    if j in a["residual"]:
        yield "residual/" + a["reasons"][j]


def evaluate(rows, syntax, audit, reference, answers):
    if (
        len(rows) != len(answers)
        or len(rows) != len(audit)
        or {r["index"] for r in rows} != set(audit)
    ):
        raise ValueError("Incomplete cohort")
    slots = defaultdict(Counter)
    groups = defaultdict(Counter)
    traces = []
    by_doc = {}
    for row, actual in zip(rows, answers, strict=True):
        idx = row["index"]
        a = audit[idx]
        question = row["question"]
        doc = Document(question, syntax[question], {})
        r = reference[question]
        if (
            idx != actual["index"]
            or actual["action"] != "teacher_review"
            or actual["answer_sha256"] != digest(row["answer"])
            or actual["source_sha256"] != digest(row["material"])
            or actual["question_sha256"] != digest(question)
            or r["question_sha256"] != actual["question_sha256"]
            or r["source_sha256"] != actual["source_sha256"]
        ):
            raise ValueError("Misaligned answer evidence")
        targets = r["targets"]
        mapped, category = mapping(doc, targets, a["subjects"])
        prior = by_doc.setdefault(question, category)
        if prior != category:
            by_doc[question] = "varies_by_rubric"
        for group in ("all", a["group"]):
            counts = groups[group]
            counts.update(
                answers=1,
                questions_with_focus=int(bool(targets)),
                source_claims_present=int(bool(r["claims"])),
                answer_claims_present=int(bool(actual["answer_claims"])),
                statements_accounted=int(actual["statements_accounted"]),
                tentative_pairs_filled=int(actual["slots_filled"]),
                old_exact=int(a["hybrid"] == a["expected"]),
            )
        decisions = []
        for j, position in enumerate(mapped):
            slot = actual["slots"][position] if position is not None else {}
            target = targets[position] if position is not None else {}
            observed = slot.get("observation", "unresolved")
            attached = slot.get("source") is not None
            matched = slot.get("answer") is not None
            path = bool(target.get("path") and target["path"]["path"])
            role = slot.get("answer_role") is not None
            lexical = slot.get("lexical_probe", "unresolved")
            offset = (slot.get("relative_measure") or {}).get("comparison")
            tally = dict(
                points=1,
                question_mapped=int(position is not None),
                path=int(path),
                answer_role=int(role),
                three_way_positions=int(path and role),
                equal_offsets=int(offset == "equal"),
                different_offsets=int(offset == "different"),
                wordnet_same_quantity=int(lexical == "same_quantity"),
                wordnet_different_quantity=int(lexical == "different_quantity"),
                source_proposed=int(attached),
                answer_proposed=int(matched),
                both_proposed=int(attached and matched),
                answer_name_checked=int(slot.get("answer_identity", False)),
                identity_checked=int(
                    slot.get("answer_identity", False)
                    and slot.get("source_identity", False)
                ),
                **{observed: 1},
            )
            for key in _masks(a, j):
                slots[key].update(tally)
            decisions.append(
                dict(
                    slot=j,
                    position=position,
                    observation=observed,
                    masks=list(_masks(a, j)),
                    expected=j in a["expected"],
                    prior=j in a["hybrid"],
                )
            )
        traces.append(dict(index=idx, alignment=category, decisions=decisions))
    return dict(
        groups=dict(groups),
        points=dict(slots),
        question_alignment=Counter(by_doc.values()),
    ), traces
