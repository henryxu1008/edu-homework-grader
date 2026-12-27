"""Read the pinned offline annotations. No private text belongs in a receipt."""

from collections import Counter
from hashlib import sha256
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, TypeAdapter

PINS = {
    "blind.json": "2d79676d794427fc5402369ba2be274f07b0198da8ac55601dc6fe6e957ff20d",
    "alpha.json": "bdb4bf75c901f44d9713c2795ec8a5a231358d3dbe8bc0e71ea036aa6f6d4d7a",
    "beta.json": "b74c12e0d7b8b8ac53b7f78301053ee786a6b036c34c9d8b056edab4f9fb5ee1",
    "gold-r2.json": "a113985d95cf04195dca3a0744f6426cf05bf5f406bcdb274cdfe3ec76b6ea99",
}
_EXPECTED = (17, 34, 78, 44, 9)


class _Record(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", str_min_length=1, hide_input_in_errors=True
    )
    id: str


class _Document(_Record):
    question: str
    lines: list[str] = Field(min_length=1)


class _Path(_Record):
    slot: int = Field(ge=0)
    steps: list[tuple[PositiveInt, str, str]] = Field(min_length=1)
    joins: list[Literal["repeat", "alias", "bridge", "pronoun"]]
    support: list[PositiveInt]


class _Gold(_Path):
    predicates: list[tuple[int, int]]
    ellipsis: list[PositiveInt]


def _read(folder, name, record):
    raw = (folder / name).read_bytes()
    if sha256(raw).hexdigest() != PINS[name]:
        raise ValueError("Annotation digest mismatch for " + name)
    return TypeAdapter(list[record]).validate_json(raw)


def _indices(values, limit):
    if len(set(values)) != len(values) or any(i > limit for i in values):
        raise ValueError("Duplicate or out-of-range annotation index")


def _anchor(line, quote, offset):
    start = line.find(quote)
    if not quote.strip() or start < 0 or start != line.rfind(quote):
        raise ValueError("Missing or ambiguous annotation anchor")
    return offset + start, offset + start + len(quote)


def _bind(row, lines, offsets):
    """Lines and ellipsis use one-based indices. Spans use Unicode offsets."""
    count = len(row.steps)
    if len(row.joins) != count - 1:
        raise ValueError("Expected one join per consecutive pair")
    _indices(row.support, len(lines))
    if isinstance(row, _Gold):
        _indices(row.ellipsis, count)
        if len(row.predicates) != count:
            raise ValueError("Expected one predicate per step")
    steps = []
    for index, (number, source, target) in enumerate(row.steps):
        if number > len(lines):
            raise ValueError("Unknown annotation line")
        line, offset = lines[number - 1], offsets[number - 1]
        step = dict(
            line=number,
            source=_anchor(line, source, offset),
            target=_anchor(line, target, offset),
        )
        if isinstance(row, _Gold):
            start, end = row.predicates[index]
            if not 0 <= start < end <= len(line) or not line[start:end].strip():
                raise ValueError("Invalid line-relative predicate")
            step.update(
                predicate=(offset + start, offset + end),
                ellipsis=index + 1 in row.ellipsis,
            )
        steps.append(step)
    return dict(steps=steps, joins=row.joins, support=row.support)


def _agreement(docs, alpha, beta, gold):
    # Only the adjudicator marked predicates and ellipsis. Exclude both from
    # agreement and from comparisons of the adjudication against the raters.
    totals = Counter()
    matches = Counter()
    outcomes = Counter(both=0, alpha_only=0, beta_only=0, neither=0)
    joins = Counter()
    disputed = set()
    ellipsis = support = 0

    def record(category, equal):
        totals[category] += 1
        matches[category] += int(equal)

    for key, final in gold.items():
        a, b = alpha[key], beta[key]
        record("paths", a == b)
        if a != b:
            disputed.add(key[0])
        record("support", a["support"] == b["support"])
        for x, y in zip(a["steps"], b["steps"], strict=True):
            record("steps", x == y)
            for end in ("source", "target"):
                record("boundaries", x[end] == y[end])
        for x, y in zip(a["joins"], b["joins"], strict=True):
            record("joins", x == y)
        shared = dict(final, steps=[])
        for step in final["steps"]:
            ellipsis += int(step["ellipsis"])
            shared["steps"].append({k: step[k] for k in ("line", "source", "target")})
        outcome = {
            (True, True): "both",
            (True, False): "alpha_only",
            (False, True): "beta_only",
            (False, False): "neither",
        }[a == shared, b == shared]
        outcomes[outcome] += 1
        joins.update(final["joins"])
        support += len(final["support"])
    for doc_id in docs:
        record("documents", doc_id not in disputed)
    result = {k: dict(agree=matches[k], total=n) for k, n in totals.items()}
    result["adjudicated"] = dict(
        paths=dict(outcomes),
        joins=dict(joins),
        ellipsis=ellipsis,
        support_lines=support,
    )
    return result


def load_annotations(folder: Path) -> tuple[dict, dict, dict]:
    """Return documents by ID, adjudicated paths by (ID, slot), and counts."""
    docs, offsets = {}, {}
    for doc in _read(folder, "blind.json", _Document):
        if doc.id in docs:
            raise ValueError("Duplicate annotation document")
        docs[doc.id] = dict(doc.model_dump(), text=" ".join(doc.lines))
        offsets[doc.id] = []
        start = 0
        for line in doc.lines:
            offsets[doc.id].append(start)
            start += len(line) + 1

    expected = {(doc_id, slot) for doc_id in docs for slot in (0, 1)}

    def paths(name, record):
        result = {}
        for row in _read(folder, name, record):
            key = (row.id, row.slot)
            if key not in expected or key in result:
                raise ValueError("Unknown or duplicate annotation path")
            result[key] = _bind(row, docs[row.id]["lines"], offsets[row.id])
        if result.keys() != expected:
            raise ValueError("Missing annotation path")
        return result

    alpha = paths("alpha.json", _Path)
    beta = paths("beta.json", _Path)
    gold = paths("gold-r2.json", _Gold)
    agreement = _agreement(docs, alpha, beta, gold)
    counts = (
        len(docs),
        len(gold),
        sum(len(row["steps"]) for row in gold.values()),
        sum(len(row["joins"]) for row in gold.values()),
        agreement["adjudicated"]["ellipsis"],
    )
    if counts != _EXPECTED or agreement["steps"]["total"] != counts[2]:
        raise ValueError("Unexpected annotation cohort size")
    return docs, gold, agreement
