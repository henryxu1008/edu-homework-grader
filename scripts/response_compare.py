"""Compare fully cited local offsets only after answer-only projection.

A number can be located in the correct clause even in a wrong answer. The
ownership observations here never count as proof of an entire event.
"""

from __future__ import annotations

from types import SimpleNamespace
from path_graph import inside, aligned
from path_frames import _tokens
from relation_paths import Document
from triad_offsets import relative, probe
from triad_match import digest
from response_roles import SCHEMA


def _offset(answer, link):
    if link["shared_from"]:
        return None
    # Reuse the strict v14 grammar. No pronoun expansion or implicit
    # comparator from the source, even when the number would agree.
    anchor = link["number"]
    owner = _tokens(answer, link["owner"])
    if len(owner) != 1:
        return None
    start = anchor[0]
    options = []
    for j in answer.sentences[answer.tokens[owner[0]]["sent"]]:
        baseline = answer.mention(j)
        if baseline and start < baseline[0] and not inside(link["owner"], baseline):
            candidate = relative(
                answer, link["predicate"], (start, baseline[1]), anchor
            )
            if candidate and not inside(link["owner"], (start, baseline[1])):
                options.append(candidate)
    return options[0] if len(options) == 1 else None


def _observe(question: Document, source: Document, answer: Document, record, trace):
    """Retain upstream coordinates verbatim. Nothing is written to the source trace."""
    if (
        trace["version"] != SCHEMA
        or trace["action"] != "teacher_review"
        or digest(question.text) != trace["question_sha256"]
        or digest(answer.text) != trace["answer_sha256"]
        or trace["question_sha256"] != record["question_sha256"]
        or digest(source.text) != record["source_sha256"]
    ):
        raise ValueError("Different input documents")
    result = []
    for i, link in enumerate(trace["links"]):
        if not link:
            continue
        if i != link["side"] or any(
            not aligned(answer, link[k]) for k in ("owner", "number", "predicate")
        ):
            raise ValueError("Misaligned role")
        item = dict(
            side=i,
            source_anchor=None,
            answer_offset=_offset(answer, link),
            source_offset=None,
            question_base=None,
            comparison="insufficient",
        )
        result.append(item)
        if tuple(tuple(t["focus"]) for t in record["targets"]) != tuple(
            map(tuple, trace["focus"])
        ):
            continue
        target = record["targets"][i]
        path = target.get("path")
        path = path and path["path"]
        if not path:
            continue
        anchor = path["observation"]["anchor"]
        if not aligned(source, anchor):
            raise ValueError("Misaligned source")
        item["source_anchor"] = anchor
        last = path["steps"][-1]
        item["source_offset"] = relative(
            source, last["predicate"], last["target"], anchor
        )
        rhs = item["answer_offset"]
        if not item["source_offset"] or not rhs:
            continue
        # Possessors, locations and recipients can identify a clause, but do
        # not by themselves license a subject-level numerical comparison.
        (verb,) = _tokens(answer, link["predicate"])
        if answer.one(verb, "nsubj") != _tokens(answer, link["owner"])[0]:
            continue
        role = dict(
            frame=0,
            anchor=link["number"],
            argument=(link["number"][0], rhs["baseline"][1]),
        )
        offset = probe(
            question,
            target["focus"],
            source,
            path,
            answer,
            [SimpleNamespace(predicate=link["predicate"])],
            role,
        )
        if offset and not any(
            inside(offset["question_reference"], s) for s in trace["focus"]
        ):
            item["question_base"] = offset["question_reference"]
            item["comparison"] = offset["comparison"]
    return dict(
        source_sha256=record["source_sha256"], positions=result, action="teacher_review"
    )


def _whole_nominal(doc, span):
    ids = _tokens(doc, span)
    roots = [
        i for i in ids if doc.tokens[i]["head"] not in ids or doc.tokens[i]["head"] == i
    ]
    if len(roots) != 1 or not aligned(doc, span):
        return False
    head = roots[0]
    return (
        doc.mention(head) == tuple(span)
        and doc.tokens[head]["dep"] not in {"compound", "amod", "poss", "flat", "conj"}
        and all(
            child in ids or doc.tokens[child]["dep"] in {"det", "punct"}
            for i in ids
            for child in doc.children[i]
        )
    )


def _complete(doc, predicate, offset):
    # No clipped prefixes, extra dependents on the number or nominal
    # qualifiers of the baseline. An omitted modifier could reverse a bound.
    (j,) = _tokens(doc, predicate)
    ids = _tokens(doc, offset["quantity"])
    return (
        ids[0] == j + 1
        and not doc.find(j, {"advmod", "neg", "aux", "auxpass"})
        and not doc.literal((predicate[1], offset["quantity"][0])).strip()
        and all(
            child in ids or doc.span([child]) == tuple(offset["operator"])
            for i in ids
            for child in doc.children[i]
        )
        and _whole_nominal(doc, offset["baseline"])
    )


def compare(question, source, answer, record, trace):
    """Keep the frozen fragment comparison separate from conservative review."""
    result = _observe(question, source, answer, record, trace)
    for item in result["positions"]:
        item["fragment"] = item["comparison"]
        if not item["question_base"]:
            continue
        i = item["side"]
        link = trace["links"][i]
        target = record["targets"][i]
        source_predicate = target["path"]["path"]["steps"][-1]["predicate"]
        reasons = []
        if not _whole_nominal(question, item["question_base"]):
            reasons.append("question_baseline")
        if not _complete(source, source_predicate, item["source_offset"]):
            reasons.append("source_scope")
        if not _complete(answer, link["predicate"], item["answer_offset"]):
            reasons.append("answer_scope")
        if (
            not _whole_nominal(answer, link["owner"])
            or answer.literal(link["owner"]).casefold()
            != question.literal(target["focus"]).casefold()
        ):
            reasons.append("incomplete_owner")
        if reasons:
            item.update(comparison="insufficient", missing=reasons)
    return result
