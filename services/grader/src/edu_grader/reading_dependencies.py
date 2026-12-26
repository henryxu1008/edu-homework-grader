"""Versioned offline dependency evidence. Never add fields to v2/v3 provider payloads."""

from __future__ import annotations

from collections import defaultdict
from hashlib import sha256 as digest
import json
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field

from .contextual_reading import TextRange, _locate
from .reading_assistance import AssistanceRequest

if TYPE_CHECKING:
    from spacy.tokens import Doc

_MAX_BYTES = 8 * 1024 * 1024


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)


class Arc(_Record):
    """Offset and dependency head within one original document, never a re-parsed clause."""

    start: int = Field(ge=0)
    end: int = Field(gt=0)
    head: int = Field(ge=0)
    sentence: int = Field(ge=0)
    dep: str = Field(pattern=r"^[A-Za-z_:]{1,32}$")
    pos: str = Field(pattern=r"^[A-Z]{1,12}$")
    # Opaque equivalence class shared by the three documents of just this request.
    lemma: int = Field(ge=0)


class Event(_Record):
    predicate: int
    actor: int | None
    objects: tuple[int, ...]
    # Pairs of preposition and its object. An indirect object has no preposition.
    links: tuple[tuple[int | None, int], ...]
    # Pairs of numeric modifier and its governor, never a bag of all sentence numbers.
    counts: tuple[tuple[int, int], ...]
    negated: bool


def _events(arcs: tuple[Arc, ...]) -> tuple[Event, ...]:
    children: dict[int, list[int]] = defaultdict(list)
    for i, token in enumerate(arcs):
        if token.head != i:
            children[token.head].append(i)

    def attached(head: int, *labels: str) -> list[int]:
        return [i for i in children[head] if arcs[i].dep in labels]

    events = []
    subjects: dict[int, list[int]] = {}
    for i, t in enumerate(arcs):
        if t.pos not in ("VERB", "AUX") or t.dep in ("aux", "auxpass"):
            continue
        actors = attached(i, "nsubj", "csubj")
        for agent in attached(i, "agent"):
            actors.extend(attached(agent, "pobj"))
        # Do not borrow a subject across distinct sentences or between different actors.
        if not actors and t.dep == "conj" and not attached(i, "nsubjpass", "agent"):
            actors = subjects.get(t.head, [])
        subjects[i] = actors
        actor = actors[0] if len(actors) == 1 and not attached(actors[0], "conj") else None
        objects = attached(i, "dobj", "nsubjpass", "attr", "acomp", "obj")
        for obj in objects:
            objects.extend(k for k in attached(obj, "conj") if arcs[k].pos in {"NOUN", "PROPN"})
        links = []
        for parent in [i, *objects]:
            for prep in attached(parent, "prep", "dative"):
                if arcs[prep].pos == "ADP":
                    links.extend((prep, k) for k in attached(prep, "pobj"))
                elif arcs[prep].dep == "dative":
                    links.append((None, prep))
        counts = tuple((n, o) for o in objects for n in attached(o, "nummod"))
        events.append(
            Event(
                predicate=i,
                actor=actor,
                objects=tuple(objects),
                links=tuple(links),
                counts=counts,
                negated=bool(attached(i, "neg")),
            )
        )
    return tuple(events)


class Document(_Record):
    tokens: tuple[Arc, ...] = Field(min_length=1, max_length=20000)
    events: tuple[Event, ...] = Field(max_length=20000)

    @classmethod
    def from_doc(cls, doc: Doc, text: str, ids: dict[str, int]) -> Document:
        if doc.text != text or not all(doc.has_annotation(k) for k in ("DEP", "POS", "LEMMA")):
            raise ValueError("Incomplete dependency input")
        tokens = tuple(
            Arc(
                start=t.idx,
                end=t.idx + len(t),
                head=t.head.i,
                dep=t.dep_,
                pos=t.pos_,
                lemma=ids.setdefault(t.lemma_.casefold(), len(ids)),
                sentence=n,
            )
            for n, sent in enumerate(doc.sents)
            for t in sent
        )
        return cls(tokens=tokens, events=_events(tokens))

    def validate_text(self, text: str) -> None:
        prior = -1
        end = 0
        roots = set()
        for i, token in enumerate(self.tokens):
            if (
                not end <= token.start < token.end <= len(text)
                or text[end : token.start].strip()
                or token.sentence not in (prior, prior + 1)
                or token.sentence < 0
                or token.head >= len(self.tokens)
                or self.tokens[token.head].sentence != token.sentence
            ):
                raise ValueError("Invalid dependency span or parent")
            prior, end = token.sentence, token.end
            if token.head == i:
                if token.dep != "ROOT" or prior in roots:
                    raise ValueError("Invalid sentence root")
                roots.add(prior)
            elif token.dep == "ROOT":
                raise ValueError("Invalid dependency root")
        if text[end:].strip() or len(roots) != prior + 1:
            raise ValueError("Incomplete dependency coverage")
        # Verify that even disconnected components reach their sentence's root.
        valid = set()
        for i in range(len(self.tokens)):
            trail = set()
            while i not in valid:
                if i in trail:
                    raise ValueError("Cyclic dependency")
                trail.add(i)
                head = self.tokens[i].head
                if head == i:
                    break
                i = head
            valid.update(trail)
        if self.events != _events(self.tokens):
            raise ValueError("Event disagrees with the dependency tree")


def _fingerprint(request: AssistanceRequest) -> str:
    raw = json.dumps(
        request.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return digest(raw.encode()).hexdigest()


def _anchors(request: AssistanceRequest) -> tuple[TextRange | None, ...]:
    def anchor(phrase):
        spans = _locate(request.reading_material, phrase)
        return spans[0] if len(spans) == 1 else None

    return tuple(anchor(p.evidence_phrases[0]) for p in request.rule.scoring_points)


class DependencyEvidence(_Record):
    schema_version: Literal["reading-dependencies-v1"]
    spacy_version: Literal["3.8.21"]
    model: Literal["en_core_web_sm"]
    model_version: Literal["3.8.0"]
    request_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    question: Document
    source: Document
    answer: Document
    # The request digest already binds point IDs and order. Only offsets leave the request.
    anchors: tuple[TextRange | None, ...] = Field(min_length=1, max_length=2)

    @classmethod
    def capture(
        cls, request: AssistanceRequest, question: Doc, source: Doc, answer: Doc
    ) -> DependencyEvidence:
        from importlib.metadata import version

        ids: dict[str, int] = {}
        record = cls(
            schema_version="reading-dependencies-v1",
            spacy_version=version("spacy"),
            model="en_core_web_sm",
            model_version=version("en-core-web-sm"),
            request_sha256=_fingerprint(request),
            anchors=_anchors(request),
            question=Document.from_doc(question, request.prompt, ids),
            source=Document.from_doc(source, request.reading_material, ids),
            answer=Document.from_doc(answer, request.text, ids),
        )
        record.validate_request(request)
        return record

    def validate_request(self, request: AssistanceRequest) -> None:
        if self.request_sha256 != _fingerprint(request) or self.anchors != _anchors(request):
            raise ValueError("Dependency input or scoring points changed")
        seen = 0
        names: dict[int, str] = {}
        ids: dict[str, int] = {}
        for doc, text in (
            (self.question, request.prompt),
            (self.source, request.reading_material),
            (self.answer, request.text),
        ):
            doc.validate_text(text)
            for t in doc.tokens:
                if t.pos == "PROPN":
                    # A name cannot become another participant through a
                    # shared lemma ID. Reject an ambiguous normalization.
                    word = text[t.start : t.end].casefold()
                    if (
                        names.setdefault(t.lemma, word) != word
                        or ids.setdefault(word, t.lemma) != t.lemma
                    ):
                        raise ValueError("Inconsistent participant identity")
                if t.lemma > seen:
                    raise ValueError("Non-local lemma index")
                if t.lemma == seen:
                    seen += 1


def dump_dependencies(path: Path, request: AssistanceRequest, evidence: DependencyEvidence) -> str:
    """Write one independent artifact exclusively. Keep its digest in a trusted receipt."""
    evidence.validate_request(request)
    raw = evidence.model_dump_json().encode()
    if len(raw) > _MAX_BYTES:
        raise ValueError("Oversized dependency record")
    with path.open("xb") as output:
        output.write(raw)
    return digest(raw).hexdigest()


def load_dependencies(path: Path, request: AssistanceRequest, sha256: str) -> DependencyEvidence:
    """No implicit migration or inference. A missing sidecar is handled by the legacy caller."""
    with path.open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES or digest(raw).hexdigest() != sha256:
        raise ValueError("Unexpected dependency digest")

    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("Duplicate dependency field")
        return dict(pairs)

    json.loads(raw, object_pairs_hook=unique)
    evidence = DependencyEvidence.model_validate_json(raw)
    evidence.validate_request(request)
    return evidence
