"""Versioned local source facts. No student score or correctness flag."""

from hashlib import sha256
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from edu_grader.reading_amounts import Amounts
from edu_grader.reading_quantities import inspect_quantities
from event_evidence import locate
from operand_evidence import Difference, extract
from path_frames import _tokens
from path_graph import Join, Step, _terms, independent_clusters, inside, propose
from relation_paths import Span

SCHEMA = "reading-path-fact-v1"


class _Evidence(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
    )


class Context(_Evidence):
    line: int = Field(gt=0)
    reference: Span
    antecedent: Span


class Observation(_Evidence):
    anchor: Span
    argument: Span
    amounts: Amounts
    difference: Difference | None


class EvidencePath(_Evidence):
    steps: tuple[Step, ...] = Field(min_length=2)
    joins: tuple[Join, ...]
    context: list[Context]
    observation: Observation


class SourceFact(_Evidence):
    schema_version: Literal["reading-path-fact-v1"] = SCHEMA
    source_sha256: str
    question_sha256: str
    slot: int = Field(ge=0, le=1)
    owner: str
    question_mention: Span | None
    retrieval: Literal[
        "missing",
        "overflow",
        "multiple_values",
        "competing_owner",
        "multiple_paths",
        "retrieved",
    ]
    action: Literal["teacher_review"] = "teacher_review"
    path: EvidencePath | None

    @model_validator(mode="after")
    def validate_chain(self):
        if (self.retrieval == "retrieved") != (self.path is not None):
            raise ValueError("Inconsistent retrieval state")
        if self.path:
            p = self.path
            if len(p.joins) != len(p.steps) - 1 or any(
                x.line >= y.line for x, y in zip(p.steps, p.steps[1:])
            ):
                raise ValueError("Disconnected steps")
            o = p.observation
            if o.argument != p.steps[-1].target or not inside(o.anchor, o.argument):
                raise ValueError("Detached terminal anchor")
            if o.difference and (
                o.difference.document_sha256 != self.source_sha256
                or o.difference.citation != o.argument
            ):
                raise ValueError("Unbound difference")
        return self


def digest(text):
    return sha256(text.encode()).hexdigest()


def context(doc, route, clusters):
    """Keep separate evidence for shortened nominal references in the final claim.

    Earlier mentions must resolve to a unique fuller description with the
    same head. A cluster never proves that two differing attributes coincide.
    """
    end = route.steps[-1]
    found = {}
    for cluster in independent_clusters(doc, clusters):
        for current in cluster:
            if not inside(current, end.target):
                continue

            def head(span):
                indices = [
                    i
                    for i in _tokens(doc, span)
                    if doc.tokens[i]["pos"] in ("NOUN", "PROPN")
                ]
                return doc.tokens[indices[-1]]["lemma"].casefold() if indices else None

            if not head(current):
                continue
            previous = [
                tuple(s)
                for s in cluster
                if s[1] <= current[0] and head(s) == head(current)
            ]
            if len(previous) != 1 or not _terms(doc, current) < _terms(
                doc, previous[0]
            ):
                continue
            prev = previous[0]
            line = doc.tokens[_tokens(doc, prev)[0]]["sent"]
            if line + 1 >= end.line or not doc.asserted(doc.sentences[line]):
                continue
            found.setdefault(tuple(current), set()).add((line + 1, prev))
    return [
        dict(line=line, reference=mention, antecedent=prev)
        for mention, choices in sorted(found.items())
        if len(choices) == 1
        for line, prev in choices
    ]


def _observation(doc, route):
    """The terminal argument can omit a unit, comparator or rate basis.
    Report a local quantity only. Never infer the missing role from a slot.
    """
    target = route.steps[-1].target
    phrase = doc.literal(target)
    result = inspect_quantities(phrase, phrase)
    return Observation(
        anchor=route.number,
        argument=target,
        amounts=result.actual if result.result == "equivalent" else (),
        difference=extract(doc, phrase),
    )


def facts(question, doc, owners, frames, clusters):
    """Always return one record per slot, including abstentions.

    The six legacy fields other than the requested entity are not inputs.
    The caller must identify the complete immutable document and capture.
    """
    if (
        len(owners) != 2
        or not all(s.strip() for s in owners)
        or owners[0].casefold() == owners[1].casefold()
    ):
        raise ValueError("Two distinct source slots required")
    records = []
    for slot, (route, state) in enumerate(propose(doc, owners, frames, clusters)):
        span = locate(question, owners[slot])
        path = (
            EvidencePath(
                steps=route.steps,
                joins=route.joins,
                context=context(doc, route, clusters),
                observation=_observation(doc, route),
            )
            if route
            else None
        )
        record = SourceFact(
            source_sha256=digest(doc.text),
            question_sha256=digest(question),
            slot=slot,
            owner=owners[slot],
            question_mention=span,
            retrieval=state,
            path=path,
        )
        records.append(record.model_dump(mode="json"))
    return records


def rebind(records, question, doc, owners, frames, clusters):
    """Parse and reproduce both facts from the pinned document and captures."""
    expected = facts(question, doc, owners, frames, clusters)

    def encode(rows):
        return json.dumps(rows, sort_keys=True, allow_nan=False)

    if encode(records) != encode(expected):
        raise ValueError("Evidence does not match the original inputs")
    return tuple(SourceFact.model_validate_json(encode(r)) for r in records)
