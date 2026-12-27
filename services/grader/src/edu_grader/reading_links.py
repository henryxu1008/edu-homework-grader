"""Bind explicit English aliases and adjacent-day references to numbered source lines.

Only resolve unique, literal links. They are prerequisites for semantic support,
never evidence that the student's entire assertion is correct.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
import re

from .contextual_reading import JointEvidence, TextRange
from .reading import _NEGATION, _contains, _content, _numbers, _words
from .reading_assistance import AssistanceRequest, _RELATIONS, _terms
from .reading_paths import Passage
from .reading_quantities import compare_quantities

_DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
_DAY = re.compile(r"\b(?:" + "|".join(_DAYS) + r")\b")
_NEXT = re.compile(r"\b(?:the )?(?:following day|next day|day after that)\b|^a day later\b")
# Require the preceding text for an explicit discourse reference. Do not
# assign a gender, infer an omitted name or authorize support from proximity.
_ANTECEDENT = re.compile(
    r"^(?:he|she|they|his|her|their|this|these|that|those|it|its|"
    r"because of this|for this reason|as a result|therefore)\b"
)
_ALIAS = re.compile(
    r"^(?:the )?(.{1,85}?) (?:is (?:also )?(?:called|known as|named)|"
    r"also known as|plays? as|calls? (?:itself|themselves)) (?:the )?([\w ]{1,60})$"
)


_NAMING_QUESTION = re.compile(
    r"^(?:what|which|how)\b.*\b(?:called|named|known as|play as)(?: respectively)?$"
    r"|^(?:what|which)\b.*\b(?:names?|nicknames?|aliases) (?:of|for|do|does|did|are|were)\b"
)


def _day(day: str, shift: int) -> str:
    return _DAYS[(_DAYS.index(day) + shift) % 7]


def _label(text: str) -> str:
    return text.removeprefix("the ")


def _predicate(text: str, names: tuple[str, ...]) -> list[str]:
    for name in names:
        if _label(text).startswith(name + " "):
            text = _label(text).removeprefix(name + " ")
            break
    return _content(text)


def _polarity_conflict(source: str, fact: str, names: tuple[str, ...], prompt: str) -> bool:
    # A trailing adjunct can negate a separate event. Ignore it only when
    # the answer restates the leading predicate and does not answer the adjunct.
    boundary = re.search(r"\b(?:without|except|instead of|but|although|even though)\b", source)
    if boundary and _NEGATION.search(source, boundary.start()):
        head, detail = source[: boundary.start()].strip(), source[boundary.end() :].strip()
        predicate, answer = _predicate(head, names), _predicate(fact, names)
        asked = set(_content(prompt)) & (set(_content(detail)) - set(predicate))
        if not _NEGATION.search(head) and _NEGATION.search(fact) and not asked:
            # A denial of the main action cannot borrow an unrelated negative.
            if set(answer) & set(predicate) or not (
                set(answer) - {"not", "no", "never"}
            ).intersection(_content(detail)):
                return True
        if answer and predicate[: len(answer)] == answer and not asked:
            source = head
    return bool(_NEGATION.search(source)) != bool(_NEGATION.search(fact))


def _linked_count_conflict(source: str, fact: str, prompt: str) -> bool:
    """Check simple counts when conversion is inconclusive, without assuming list order."""

    def counts(text: str) -> dict[tuple[str, ...], list[str]]:
        words = text.split()
        result = {}
        for i, word in enumerate(words):
            number = _numbers([word])
            if not number:
                continue
            # Bind the count to its following phrase. Repeated or bare
            # labels keep their internal order, e.g. a score of 3 to 2.
            end = i + 1
            while end < len(words) and words[end] not in {"and", "or", "but"}:
                if _numbers([words[end]]):
                    break
                end += 1
            result.setdefault(tuple(words[i + 1 : end]), []).extend(number)
        return result

    expected, actual = counts(source), counts(fact)
    if not expected or not actual:
        return False
    if any(expected[label] != actual[label] for label in expected.keys() & actual.keys()):
        return True
    if len(expected) > 1:
        # Only a distinguishing term can narrow the requested counts. In
        # "gold medals" and "silver medals", "medals" alone selects neither.
        terms = {label: set(_terms(" ".join(label))) for label in expected}
        frequency = Counter(term for words in terms.values() for term in words)
        asked = {term for term in _terms(_words(prompt)) if frequency[term] == 1}
        requested = {label for label, words in terms.items() if words & asked}
        if requested and actual.keys() <= expected.keys():
            # All supplied counts were checked above, including extra details.
            return not requested <= actual.keys()
        if len(requested) == 1 and actual.keys() == {()}:
            # A bare count can inherit a single explicit referent from the question.
            return actual[()] != expected[next(iter(requested))]
    # Different wording does not establish different referents. A changed
    # inventory of numbers still requires a teacher to check the claim.
    return Counter(_numbers(source.split())) != Counter(_numbers(fact.split()))


@dataclass(frozen=True)
class EvidencePath:
    anchor: int
    required: frozenset[int]
    names: tuple[str, ...] = ()
    assertion: str = ""
    ambiguous: bool = False

    assertion_line: int | None = None
    unrelated: frozenset[int] = frozenset()

    def incomplete(
        self,
        ids: list[int],
        fact: str | None,
        prompt: str = "",
        *,
        raw_claim: str | None = None,
    ) -> bool:
        if (
            self.ambiguous
            or not self.required.issubset(ids)
            or (self.assertion_line is not None and self.assertion_line not in ids)
            or self.unrelated.intersection(ids)
        ):
            return True
        if self.names and not fact:
            return True
        if not self.assertion:
            return False
        if not fact:
            return True
        # The anchor may identify the team while a different sentence records
        # its result. An alias match alone cannot rescue the opposite result.
        source = _words(self.assertion)
        if _polarity_conflict(source, fact, self.names, _words(prompt)):
            return True
        # Only the raw slices preserve fractions, percentages and signs.
        claim = fact if raw_claim is None else raw_claim
        quantity = compare_quantities(self.assertion, claim)
        if quantity == "conflict":
            return True
        # Optional converters may be unavailable. A changed count in a
        # linked action cannot then inherit support from a name definition.
        if quantity == "unknown":
            if _linked_count_conflict(source, fact, prompt):
                return True
            if re.findall(r"[%/¼½¾−]|-(?=\d)", self.assertion) != re.findall(
                r"[%/¼½¾−]|-(?=\d)", claim
            ):
                return True
        expected, actual = set(_content(source)), set(_content(fact))
        return any(
            len(group) == 2
            and expected & group
            and actual & group
            and not (actual & expected & group)
            for group in _RELATIONS
        )


@dataclass(frozen=True)
class Links:
    paths: tuple[EvidencePath, ...]
    labels: dict[str, str]
    relative: tuple[str, str] | None

    def normalize(self, text: str) -> str:
        value = _words(text)
        for alias, name in self.labels.items():
            value = re.sub(rf"\b{re.escape(alias)}\b", lambda _: name, value)
        if self.relative:
            day, other = self.relative
            # "On Tuesday, a day after X did" assigns X to Monday. "A day
            # later" instead moves forward. Only map a separate clause.
            if _DAY.search(value):
                return value
            if _day(day, -1) == other:
                value = re.sub(r"^(?:a|one|1) day after (?=\w)", other + " ", value)
                value = re.sub(r"\b(?:a|one|1) day earlier$", other, value)
            if _day(day, 1) == other:
                value = re.sub(r"^(?:a|one|1) day before (?=\w)", other + " ", value)
                value = re.sub(r"\b(?:a|one|1) day later$", other, value)
        return value


# An explicit title can be the only bridge between a question about a
# role and an action attributed to a proper name. Never infer it from a
# nearby noun or the article alone.
_ROLE_NAME = r"(?P<name>[A-Z][a-z]+(?: [A-Z][a-z]+){0,2})"
_ROLE_TITLE = r"(?P<title>[a-z]+(?: [a-z]+){0,3})"
_ROLE_PAIRS = (
    re.compile(rf"{_ROLE_NAME} (?:is|was) the {_ROLE_TITLE}"),
    re.compile(rf"[Tt]he {_ROLE_TITLE} (?:is|was) {_ROLE_NAME}"),
)


def _titles(material: str, lines: list[TextRange]) -> dict[str, dict[str, int]]:
    titles: dict[str, dict[str, int]] = {}
    for number, span in enumerate(lines, 1):
        text = material[span.start : span.end].strip().rstrip(".!")
        for pattern in _ROLE_PAIRS:
            if match := pattern.fullmatch(text):
                name = _words(match["name"])
                if name not in {"it", "he", "she", "this", "that", "there", "who"}:
                    titles.setdefault(match["title"], {}).setdefault(name, number)
                break
    return titles


def _antecedents(texts: dict[int, str], line: int) -> set[int]:
    """A new grammatical subject ends the chain of mandatory pronoun links."""
    marker = _ANTECEDENT.match(texts[line])
    result = set()
    while line > 1 and marker:
        line -= 1
        result.add(line)
        previous = _ANTECEDENT.match(texts[line])
        if not previous or previous[0] != marker[0]:
            break
        marker = previous
    return result


def link_passage(
    request: AssistanceRequest, baseline: JointEvidence, lines: list[TextRange]
) -> Links:
    passage = Passage(request, lines)
    texts = passage.words
    definitions = {}
    dates = {}
    for n, text in texts.items():
        alias = _ALIAS.fullmatch(text)
        if alias:
            definitions[n] = alias.groups()
        days = _DAY.findall(text)
        if len(days) == 1:
            dates[n] = (days[0], {n})
        elif not days and n - 1 in dates and _NEXT.search(text):
            previous, evidence = dates[n - 1]
            dates[n] = (_day(previous, 1), evidence | {n})

    subjects = [_words(p.subject) for p in request.rule.scoring_points]
    titles = _titles(request.reading_material, lines)
    question = _words(request.prompt)
    asks_for_names = _NAMING_QUESTION.search(question) is not None
    labels: dict[str, str] = {}
    paths = []
    points = zip(request.rule.scoring_points, baseline.points, subjects, strict=True)
    for index, (point, old, subject) in enumerate(points):
        anchor = old.context.anchor
        if not anchor:
            raise ValueError("Unverified semantic reference")
        line = next(
            (
                i
                for i, span in enumerate(lines, 1)
                if span.start <= anchor.start < anchor.end <= span.end
            ),
            None,
        )
        if line is None:
            raise ValueError("Unverified semantic reference")
        required = {line}
        ambiguous = False
        names = ()
        assertion_line = None
        if line in dates and len(dates[line][1]) > 1:
            date, evidence = dates[line]
            required.update(evidence)
            ambiguous = subject in _DAYS and date != subject
        anchor_text = texts[line]
        for title, people in titles.items():
            if _contains(anchor_text, title):
                # The question may supply the name and the action the role.
                # A name in a different point is not this point's identity.
                for person, evidence in people.items():
                    if _contains(anchor_text, person) or not (
                        _label(subject) == person or (not subject and _contains(question, person))
                    ):
                        continue
                    if len(people) != 1:
                        ambiguous = True
                    else:
                        required.add(evidence)
                continue
            if not (
                _label(subject) == title or (not subject and _contains(question, "the " + title))
            ):
                continue
            for person, evidence in people.items():
                if not _contains(anchor_text, person) or _contains(question, person):
                    continue
                if len(people) != 1:
                    ambiguous = True
                else:
                    required.add(evidence)
        expected = _label(_words(point.evidence_phrases[0]))
        for n, pair in definitions.items():
            canonical, alias = pair
            if line == n and asks_for_names:
                # Here the alias is the answer itself. Replacing it with the
                # subject would erase the very detail being checked.
                names = pair
            elif line == n:
                actions = [
                    j
                    for j, text in texts.items()
                    if j not in definitions
                    and (
                        any(_contains(text, name) for name in pair)
                        or (j == n + 1 and _ANTECEDENT.match(text))
                    )
                    and (subject not in _DAYS or dates.get(j, (None,))[0] == subject)
                ]
                if not actions and expected == alias and subject and _label(subject) not in pair:
                    # The requested answer is the alias itself. Its defining
                    # description may link to the owner through a unique noun
                    # bridge even when the action never names the alias.
                    bridge = passage.bridge_lines(index, {line})
                    actions = [j for j in bridge if _contains(texts[j], subject)]
                    if len(actions) == 1:
                        required.update(bridge)
                if len(actions) == 1:
                    action = actions[0]
                    assertion_line = action
                    required.update(dates[action][1] if action in dates else {action})
                else:
                    ambiguous = True
                names = pair
            elif any(
                _contains(anchor_text, action_name)
                and (
                    _label(subject) in pair
                    or expected in pair
                    or (not subject and _contains(question, question_name))
                )
                for action_name, question_name in (pair, pair[::-1])
            ):
                if names and names != pair:
                    ambiguous = True
                required.add(n)
                assertion_line = line
                names = pair
            else:
                continue
            if any(other != pair and other[1] == alias for other in definitions.values()):
                ambiguous = True
            if _label(subject) in pair and not asks_for_names:
                other = alias if _label(subject) == canonical else canonical
                if other in subjects or labels.get(other, subject) != subject:
                    ambiguous = True
                else:
                    labels[other] = subject
        # Resolve the assertion's antecedent before looking for a missing
        # entity. A pronoun inside a bridge may describe an unrelated actor.
        # Never truncate dependencies to the wire limit.
        required.update(_antecedents(texts, assertion_line or line))
        required.update(passage.bridge_lines(index, required))
        paths.append(
            EvidencePath(
                anchor=line,
                required=frozenset(required),
                names=names,
                assertion=passage.raw[assertion_line] if assertion_line else "",
                ambiguous=ambiguous,
                assertion_line=assertion_line,
                unrelated=passage.unrelated(index, required),
            )
        )
    if len(paths) == 2 and labels and set(paths[0].names) & set(paths[1].names):
        # Co-referential subjects cannot be uniquely assigned.
        labels.clear()
        paths = [replace(p, ambiguous=True) for p in paths]
    relative = None
    if len(subjects) == 2 and all(day in _DAYS for day in subjects):
        explicit = _DAY.findall(_words(request.text))
        if len(explicit) == 1 and explicit[0] in subjects:
            if re.search(r"\b(?:days? (?:after|before|earlier|later))\b", _words(request.text)):
                relative = (explicit[0], subjects[1 - subjects.index(explicit[0])])
    return Links(tuple(paths), labels, relative)


def citation_options(
    request: AssistanceRequest, links: Links, spans: list[TextRange]
) -> list[list[str]]:
    """Rank short citation paths without inserting any quotation into the verdict."""
    if not 3 <= len(spans) <= 8:
        return [[] for _ in links.paths]
    passage = Passage(request, spans)
    ordered = []
    for i, path in enumerate(links.paths):
        required = path.required if len(path.required) <= 3 else frozenset({path.anchor})
        others = {other.anchor for j, other in enumerate(links.paths) if j != i}
        ordered.append(passage.options(i, required, others))
    return ordered
