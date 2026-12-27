"""Offline diagnostics on v11 six-field extractions, independent of new proofs."""

import re

from edu_grader.reading_multifact_review import Target
from edu_grader.reading_quantities import inspect_quantities
from event_evidence import locate
from event_pairs import number
from relation_paths import Document


def _sentences(doc: Document, phrase: str) -> set[int]:
    """Keep original offsets and every occurrence, including overlapping matches."""
    if not phrase:
        return set()
    pattern = rf"(?<!\w)(?=({re.escape(phrase)})(?!\w))"
    return {
        token["sent"]
        for match in re.finditer(pattern, doc.text, re.IGNORECASE)
        for token in doc.tokens
        if token["start"] < match.end(1) and token["end"] > match.start(1)
    }


def audit_point(
    question: Document,
    source: Document,
    answer: Document,
    left: list[str],
    right: list[str],
    target: Target,
    paired: dict,
) -> dict[str, bool]:
    """Count literal coverage and old gates. Co-occurrence cannot prove ownership."""
    a, b = number(left[5]), number(right[5])
    missing = a is None or b is None
    x, y = left[4], right[4]

    def unique(index):
        return bool(
            locate(source.text, left[index]) and locate(answer.text, right[index])
        )

    check = inspect_quantities(target.reference, target.answer_quote or "")
    flags = dict(
        equal_value=not missing and a == b,
        missing_value=missing,
        opposite_sign_only=b is not None and a != b and a == -b,
        equal_unit=bool(left[3]) and left[3] == right[3],
        both_owners_unique=unique(0),
        both_evidence_unique=unique(1),
        shared_base_in_question=x == y and bool(locate(question.text, x)),
        both_bases_empty=not x and not y,
        one_base_empty=bool(x) != bool(y),
        different_nonempty_bases=bool(x and y) and x != y,
        v11_anchored=paired.get("anchored") is True,
        v11_cited=paired.get("cited") is True,
        v11_independent_quantity=paired.get("independent_quantity") is True,
        answer_quote_unknown=check.result == "unknown",
    )
    for side, doc, fields in (("source", source, left), ("answer", answer, right)):
        owner, evidence = (_sentences(doc, field) for field in fields[:2])
        same = bool(owner & evidence)
        absent = not owner or not evidence
        flags[side + "_same_sentence"] = same
        flags[side + "_cross_sentence"] = not absent and not same
        flags[side + "_missing"] = absent
        if side == "answer":
            flags["answer_owner_absent"] = not owner
    return flags
