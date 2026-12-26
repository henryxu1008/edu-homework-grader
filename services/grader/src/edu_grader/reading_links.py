"""Bind explicit English aliases and adjacent-day references to numbered source lines.

Only resolve unique, literal links. They are prerequisites for semantic support,
never evidence that the student's entire assertion is correct.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from itertools import combinations
import re

from .contextual_reading import JointEvidence, TextRange
from .reading import _NEGATION, _contains, _content, _numbers, _words
from .reading_assistance import AssistanceRequest, _RELATIONS, _terms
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

    def incomplete(self, ids: list[int], fact: str | None, prompt: str = "") -> bool:
        if self.ambiguous or not self.required.issubset(ids):
            return True
        if self.names and not fact:
            return True
        if not self.assertion:
            return False
        if not fact:
            return True
        # The anchor may identify the team while a different sentence records
        # its result. An alias match alone cannot rescue the opposite result.
        if _polarity_conflict(self.assertion, fact, self.names, _words(prompt)):
            return True
        quantity = compare_quantities(self.assertion, fact)
        if quantity == "conflict":
            return True
        # Optional converters may be unavailable. A changed count in a
        # linked action cannot then inherit support from a name definition.
        if quantity == "unknown" and _linked_count_conflict(self.assertion, fact, prompt):
            return True
        expected, actual = set(_content(self.assertion)), set(_content(fact))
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


def link_passage(
    request: AssistanceRequest, baseline: JointEvidence, lines: list[TextRange]
) -> Links:
    texts = [_words(request.reading_material[s.start : s.end]) for s in lines]
    definitions = {}
    dates = {}
    for n, text in enumerate(texts, 1):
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
    for point, old, subject in zip(
        request.rule.scoring_points, baseline.points, subjects, strict=True
    ):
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
        assertion = ""
        if line > 1 and _ANTECEDENT.search(texts[line - 1]):
            required.add(line - 1)
        if line in dates and len(dates[line][1]) > 1:
            date, evidence = dates[line]
            required.update(evidence)
            ambiguous = subject in _DAYS and date != subject
        anchor_text = texts[line - 1]
        for title, people in titles.items():
            if _contains(anchor_text, title):
                continue
            if not (_label(subject) == title or _contains(question, "the " + title)):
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
                    for j, text in enumerate(texts, 1)
                    if j not in definitions
                    and _contains(text, alias)
                    and (subject not in _DAYS or dates.get(j, (None,))[0] == subject)
                ]
                if len(actions) == 1:
                    action = actions[0]
                    assertion = texts[action - 1]
                    required.update(dates[action][1] if action in dates else {action})
                elif actions or subject in _DAYS or _label(subject) in pair:
                    ambiguous = True
                names = pair
            elif _contains(texts[line - 1], alias) and (
                _label(subject) in pair
                or expected in pair
                or _contains(_words(request.prompt), canonical)
            ):
                if names and names != pair:
                    ambiguous = True
                required.add(n)
                assertion = texts[line - 1]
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
        paths.append(EvidencePath(line, frozenset(required), names, assertion, ambiguous))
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


# Retrieval is independent of the student answer and its score. Question
# terms absent from the anchor identify facts that another line may supply.
_LINK_BACK = re.compile(
    r"\b(?:this|that|these|those|it|its|their|them|they|he|she|his|her|there|then|"
    r"for that reason|as a result|in turn|so did|did so|the same|following|later|earlier)\b"
)
_BACKGROUND = frozenset(
    "who what where when which why how did does were was give state answer each both and or for with from about into have had than their this that they some other".split()
)


def citation_options(
    request: AssistanceRequest, links: Links, spans: list[TextRange]
) -> list[list[str]]:
    """Rank short citation paths without inserting any quotation into the verdict."""
    if not 3 <= len(spans) <= 8:
        return [[] for _ in links.paths]
    texts = [_words(request.reading_material[s.start : s.end]) for s in spans]

    def keys(t: str) -> set[str]:
        return {w for w in _terms(t) if len(w) > 2} - _BACKGROUND

    terms = list(map(keys, texts))
    frequency = Counter(w for words in terms for w in words)
    question = keys(_words(request.prompt))
    subjects = [keys(_words(p.subject)) for p in request.rule.scoring_points]
    ordered = []
    for i, path in enumerate(links.paths):
        required = path.required if len(path.required) <= 3 else frozenset({path.anchor})
        other = set().union(*(words for n, words in enumerate(subjects) if n != i)) - subjects[i]
        missing = (question | subjects[i]) - set().union(*(terms[n - 1] for n in required)) - other
        candidates = {}
        for n, words in enumerate(terms, 1):
            if n in required:
                continue
            # A later clause may supply the *effect* of a quoted cause or
            # establish an identity. Both directions matter.
            shared = missing & words
            value = sum(1 / frequency[w] for w in sorted(shared))
            if shared & subjects[i]:
                value += 1.5
            if words & other and not words & subjects[i]:
                value -= 1
            if any(n == ref + 1 for ref in required) and _LINK_BACK.search(texts[n - 1]):
                value += 1.1
            if any(n + 1 == ref and _LINK_BACK.search(texts[ref - 1]) for ref in required):
                value += 1.1
            if any(a.anchor == n and j != i for j, a in enumerate(links.paths)):
                value -= 1.5
            candidates[n] = value - 0.95
        # Explicit dependencies are hard requirements. Topical guesses must
        # not consume the last slot and make a better path impossible.
        choices = {}
        needs_context = len(required) == 1 and any(v > 0 for v in candidates.values())
        for size in range(int(needs_context), 4 - len(required)):
            for extra in combinations(candidates, size):
                ids = sorted(required.union(extra))
                # Prefer a coherent chain to unrelated neighbours. Reward
                # new question coverage once, rather than repeated words.
                score = sum(candidates[n] for n in extra)
                if len(extra) == 2:
                    a, b = extra
                    repeated = terms[a - 1] & terms[b - 1] & missing
                    score -= sum(1 / frequency[w] for w in sorted(repeated))
                    if b == a + 1 and _LINK_BACK.search(texts[b - 1]):
                        score += 0.85
                    bridge = (terms[a - 1] & terms[b - 1]) - question
                    if bridge:
                        score += min(1.0, sum(1 / frequency[w] for w in sorted(bridge)))
                    score -= 0.4
                choices["+".join(map(str, ids))] = score
        ordered.append(sorted(choices, key=choices.get, reverse=True))
    return ordered
