"""Per-point provenance for reading review. Never combine claims across scoring points."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .contextual_reading import JointEvidence, ReadingContext, TextRange
from .reading import _clauses, _contains, _owned_fact, _words, _content
from .reading_assistance import _COLORS, AssistanceRequest
from .reading_links import EvidencePath, Links, citation_options, link_passage


@dataclass(frozen=True)
class Claim:
    text: str
    quote: TextRange
    fact: str | None
    owner_text: str = ""
    restored: bool = False


def _subject_forms(request: AssistanceRequest, subjects: list[str]) -> dict[str, str]:
    """Only expand unambiguous subject prefixes, never words inside a predicate."""
    names = [s.removeprefix("the ") for s in subjects]
    if len(set(names)) != 2:
        return {}
    forms = dict(zip(names, subjects, strict=True))
    passage, answer = _words(request.reading_material), _words(request.text)
    for name, subject in zip(names, subjects, strict=True):
        # A marked topic can use the plural of a category in the passage.
        # Do not conflate counts or guess the name of a person.
        if (
            re.fullmatch(r"[a-z]{3,}", name)
            and not name.endswith("s")
            and (_contains(passage, name + "s") or _contains(passage, "the " + name))
            and name + "s" not in names
            and re.search(rf"\b{name}s\s*:", request.text, re.IGNORECASE)
        ):
            forms[name + "s"] = subject
    # Two full, determiner-led objects can be abbreviated to their heads
    # when the source and question each give exactly one possible expansion.
    # Never expand a name in the middle of an action or a competing noun.
    heads = [name.split()[-1] for name in names]
    if len(set(heads)) == 2 and all(s.startswith("the ") for s in subjects):
        for name, head, subject in zip(names, heads, subjects, strict=True):
            if (
                len(name.split()) > 1
                and head not in forms
                and all(
                    _contains(text, name) and text.split().count(head) == 1
                    for text in (passage, _words(request.prompt))
                )
                and _contains(answer, "the " + head)
                and answer.split().count(head) == 1
            ):
                forms[head] = subject
    first, second = [s.split() for s in names]
    if (
        len(first) == len(second) == 2
        and first[1] == second[1]
        and {first[0], second[0]} <= _COLORS
        and all(_contains(passage, name) for name in names)
    ):
        # "the blue one" needs the same explicit head noun in the other
        # phrase. A pair of bare colours or two different nouns is ambiguous.
        for i, name in enumerate(names):
            pronoun = name.split()[0] + " one"
            if _contains(answer, names[1 - i]) and _contains(answer, pronoun):
                forms[pronoun] = subjects[i]
    return forms


def claim_for(request: AssistanceRequest, index: int, links: Links) -> Claim:
    """Resolve attribution and quotation together. Never cut normalized text for display."""
    answer = request.text
    full = TextRange(start=0, end=len(answer))
    points = request.rule.scoring_points
    if len(points) == 1:
        return Claim(answer, full, _words(answer))

    subjects = [_words(p.subject) for p in points]
    forms = _subject_forms(request, subjects)
    aliases = {}
    for pair in ({"daybreak", "dawn"}, {"midday", "noon"}):
        # Do not collapse distinct rubric labels or rewrite a person's name.
        labels = pair.intersection(subjects)
        if len(labels) == 1:
            label = next(iter(labels))
            if re.search(
                rf"\b(?:at|by|before|after|until) {label}\b", _words(request.reading_material)
            ):
                aliases[next(iter(pair - labels))] = label

    # A shared generic group suffix can be omitted when each proper name is
    # unique, present in the source and distinct from all linked identities.
    short = [
        re.fullmatch(r"(?:[Tt]he )?([A-Z][a-z]+) (club|team|group|class|school)", p.subject)
        for p in points
    ]
    if all(short) and short[0][2] == short[1][2] and short[0][1] != short[1][1]:
        for label, match in zip(subjects, short, strict=True):
            name = match[1]
            if (
                name.lower() not in links.labels
                and len(re.findall(rf"\b{name}\b", request.reading_material)) == 1
                and _contains(_words(request.reading_material), label.removeprefix("the "))
                and re.search(rf"\b{name}\b(?! {match[2]}\b)", answer)
            ):
                aliases[name.lower()] = label
    colors = [s.removeprefix("the ").removesuffix(" team") for s in subjects]
    uniform = (
        all(s.endswith(" team") for s in subjects)
        and len(set(colors)) == 2
        and set(colors) <= _COLORS
        and set(colors) <= set(_words(request.reading_material).split())
    )

    def normalize(value: str) -> str:
        value = links.normalize(value)
        if uniform:
            for color, label in zip(colors, subjects, strict=True):
                value = re.sub(
                    rf"\b(?:the )?(?:runners|players|athletes|competitors|those) in {color}\b",
                    label,
                    value,
                )
        value = " ".join(aliases.get(w, w) for w in value.split())
        bare = value.removeprefix("the ")
        for name, subject in forms.items():
            if bare == name or bare.startswith(name + " "):
                return subject + bare[len(name) :]
        return value

    clauses = _clauses(answer, subjects, normalize=normalize)
    matches = [c for c in clauses if c.mentions(subjects[index])]
    if len(matches) != 1 or matches[0].mentions(subjects[1 - index]):
        return Claim(answer, full, None)
    original = matches[0].original.rstrip(",")
    if answer.count(original) != 1:
        return Claim(answer, full, None)
    start = answer.index(original)
    fact, error = _owned_fact(points[index], points, clauses)
    # A label alone ("at dawn and noon ...") cannot provide two assertions.
    if not set(_content(fact)) - {"at", "by", "in", "during", "before", "after", "until"}:
        fact = ""
    if not error and len(links.paths) == 2:
        other = links.paths[1 - index]
        own = links.paths[index]
        if (
            other.names
            and other.names != own.names
            and any(f" {alias} " in f" {_words(original)} " for alias in other.names)
        ):
            error = "other_fact"
        if links.relative and len(clauses) != 2:
            error = "ambiguous_date"
    clause = matches[0]
    raw = original.partition(":")[2] if clause.label else original
    owner_text = f"{clause.label} {clause.text}" if clause.label else clause.text
    # Expanding a pronoun can also make an otherwise unsplittable sentence
    # look like two claims. Verify the explicit noun's own predicate too.
    literal = _words(original.partition(":")[0])
    original_topic = literal.removeprefix("the ")
    restored = any(
        name.endswith(" one") and name != subject.removeprefix("the ")
        for name, subject in forms.items()
    ) or any(
        subject == subjects[index]
        and (original_topic == name or original_topic.startswith(name + " "))
        and (literal != subject if clause.label else not _contains(literal, subject))
        for name, subject in forms.items()
    )
    return Claim(
        raw,
        TextRange(start=start, end=start + len(original)),
        None if error or not fact else fact,
        owner_text,
        restored,
    )


def _lines(material: str) -> list[TextRange]:
    # Number literal slices, never let generated text become quoted evidence.
    lines = []
    for m in re.finditer(r"\S.*?(?:(?<=[.!?。！？])(?=\s)|(?=\n)|\Z)", material):
        end = m.start() + len(m.group().rstrip())
        if end > m.start():
            lines.append(TextRange(start=m.start(), end=end))
    if not lines or len(lines) > 60 or any(s.end - s.start > 600 for s in lines):
        raise ValueError("Passage outside semantic review bounds")
    return lines


@dataclass(frozen=True)
class SourceFact:
    """Literal parser observations confined to one anchor sentence."""

    text: str
    actor: str
    action: str
    object: str
    time: str
    condition: str
    cause: str

    @classmethod
    def read(cls, material: str, context: ReadingContext, reference: str) -> SourceFact:
        span = context.source
        if not span or not 0 <= span.start < span.end <= len(material):
            raise ValueError("Unverified semantic source")

        def literal(part: TextRange | None) -> str:
            if part is None:
                return ""
            if not span.start <= part.start < part.end <= span.end:
                raise ValueError("Unverified semantic source")
            return material[part.start : part.end]

        # Match the parser's literal locator. Word normalization would erase
        # decimal points, signs, slashes and percent symbols.
        if literal(context.anchor).casefold().split() != reference.casefold().split():
            raise ValueError("Unverified semantic reference")
        return cls(
            literal(span),
            literal(context.subject),
            literal(context.action),
            literal(context.object),
            literal(context.time),
            literal(context.condition),
            literal(context.cause),
        )


@dataclass(frozen=True)
class PointFact:
    number: int
    owner: str
    reference: str
    source: SourceFact
    path: EvidencePath
    options: tuple[str, ...]
    claim: Claim

    @property
    def amount_reference(self) -> str:
        """An identity definition locates the entity. Its linked event carries the amount."""
        if self.path.assertion_line and self.path.assertion_line != self.path.anchor:
            return self.path.assertion
        return self.reference

    def model_input(self) -> dict:
        # Deliberately do not serialize this record: it has private assessment
        # context. The provider sees only the question, literal rubric and text.
        point = dict(
            point=self.number,
            subject=self.owner,
            reference=self.reference,
            anchor_line=self.path.anchor,
        )
        if 1 < len(self.path.required) <= 3:
            point["required_lines"] = sorted(self.path.required)
        if self.options:
            point["citation_options"] = list(self.options)
        return point


@dataclass(frozen=True)
class FactPlan:
    lines: tuple[TextRange, ...]
    points: tuple[PointFact, ...]

    def citations(
        self, fact: PointFact, number: int, ids: list[int], mapped: bool
    ) -> list[TextRange]:
        if (
            number != fact.number
            or not 1 <= len(ids) <= 3
            or len(set(ids)) != len(ids)
            or min(ids) < 1
            or max(ids) > len(self.lines)
            or fact.path.anchor not in ids
            or (mapped and "+".join(map(str, sorted(ids))) not in fact.options)
        ):
            raise ValueError("Invalid evidence attribution")
        return [self.lines[n - 1] for n in sorted(ids)]


def prepare_facts(request: AssistanceRequest, baseline: JointEvidence) -> FactPlan:
    """Bind the question, the observed fact, the student's quote and its evidence path once."""
    if (
        len(request.text) > 600
        or len(request.prompt) > 1200
        or len(request.reading_material) > 6000
    ):
        raise ValueError("Request outside semantic review bounds")
    lines = _lines(request.reading_material)
    links = link_passage(request, baseline, lines)
    options = citation_options(request, links, lines)
    points = []
    for i, (ref, old, path, choices) in enumerate(
        zip(request.rule.scoring_points, baseline.points, links.paths, options, strict=True)
    ):
        if old.code != ref.id or "source" in old.risks:
            raise ValueError("Unverified semantic source")
        reference = ref.evidence_phrases[0]
        points.append(
            PointFact(
                i + 1,
                ref.subject,
                reference,
                SourceFact.read(request.reading_material, old.context, reference),
                path,
                tuple(choices),
                claim_for(request, i, links),
            )
        )
    return FactPlan(tuple(lines), tuple(points))
