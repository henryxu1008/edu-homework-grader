"""Joint E4 teacher review. Text stays in the snapshots, references use Unicode offsets."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from .english_dependencies import SemanticSimilarity
from .nli_model import SNAPSHOTS
from .reading import _clauses, _contains, _owned_fact, _words
from .reading_assistance import AssistanceRequest, ReadingPointEvidence, Risk, assist_reading
from .reading_nli import Entailment

if TYPE_CHECKING:
    from spacy.pipeline import Lemmatizer
    from spacy.tokens import Doc, Span, Token

    from .reading_dependencies import DependencyEvidence


Focus = Literal["cause", "purpose", "sequence", "place", "quantity", "comparison", "detail"]


class TextRange(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    start: int = Field(ge=0)
    end: int = Field(gt=0)


class ReadingContext(BaseModel):
    focus: Focus
    source: TextRange | None = None
    anchor: TextRange | None = None
    subject: TextRange | None = None
    action: TextRange | None = None
    object: TextRange | None = None
    time: TextRange | None = None
    condition: TextRange | None = None
    cause: TextRange | None = None


class JointPoint(ReadingPointEvidence):
    context: ReadingContext


class JointEvidence(BaseModel):
    schema_version: Literal["reading-evidence-v2"] = "reading-evidence-v2"
    model: str = SNAPSHOTS["deberta"][0]
    requires_review: Literal[True] = True
    points: list[JointPoint]


@dataclass(frozen=True)
class Observation:
    context: ReadingContext
    risks: tuple[Risk, ...] = ()


class Parser(Protocol):
    def extract(self, request: AssistanceRequest) -> list[Observation]: ...


def joint_review(
    request: AssistanceRequest, similarity: SemanticSimilarity, model: Entailment, parser: Parser
) -> JointEvidence:
    return _assemble(request, similarity, model, parser.extract(request))


def joint_review_with_dependencies(
    request: AssistanceRequest,
    similarity: SemanticSimilarity,
    model: Entailment,
    parser: ContextParser,
) -> tuple[JointEvidence, DependencyEvidence]:
    """Opt-in for new offline captures only. Neither result embeds the other."""
    observations, evidence = parser.extract_with_dependencies(request)
    return _assemble(request, similarity, model, observations), evidence


def _assemble(
    request: AssistanceRequest,
    similarity: SemanticSimilarity,
    model: Entailment,
    context: list[Observation],
) -> JointEvidence:
    # The joint checks may add reasons for manual inspection. They cannot
    # override a warning from the original per-fact analysis.
    baseline = assist_reading(request.rule, request.text, similarity, model)
    points = []
    for item, obs in zip(baseline.points, context, strict=True):
        risks = list(dict.fromkeys([*item.risks, *obs.risks]))
        points.append(
            JointPoint(
                code=item.code,
                risks=risks,
                reason="needs_check" if risks else item.reason,
                context=obs.context,
            )
        )
    return JointEvidence(points=points)


def _focus(question: str) -> Focus:
    text = _words(question)
    if re.search(r"\b(purpose|goal|aim|hope to|want to|want .* to|in order to)\b", text):
        return "purpose"
    if re.search(r"\b(why|cause[ds]?|reason|led to|resulted in)\b", text):
        return "cause"
    if re.search(r"\b(how (many|much|long|far|often|high|fast)|number of|distance)\b", text):
        return "quantity"
    if re.search(r"\b(where|location|located|position)\b", text):
        return "place"
    if re.search(r"\b(when|before|after|first|last|next|earlier|later|then|order)\b", text):
        return "sequence"
    if re.search(r"\b(each|both|differ|compare|respectively)\b", text):
        return "comparison"
    return "detail"


def _locate(text: str, phrase: str) -> list[TextRange]:
    pattern = r"(?<!\w)" + r"\s+".join(re.escape(x) for x in phrase.split()) + r"(?!\w)"
    return [
        TextRange(start=m.start(), end=m.end()) for m in re.finditer(pattern, text, re.IGNORECASE)
    ]


def _span(s: Span) -> TextRange:
    return TextRange(start=s.start_char, end=s.end_char)


def _word(t: Token | None) -> TextRange | None:
    return None if t is None else TextRange(start=t.idx, end=t.idx + len(t))


def _predicate(token: Token) -> Token | None:
    for ancestor in (token, *token.ancestors):
        if ancestor.pos_ in ("VERB", "AUX"):
            return ancestor
    return None


def _child(token: Token | None, *deps: str) -> Token | None:
    if token is None:
        return None
    return next((t for t in token.children if t.dep_ in deps), None)


def _actor(token: Token | None) -> Token | None:
    if token is None:
        return None
    agent = _child(token, "agent")
    if agent is not None:
        return _child(agent, "pobj")
    subject = _child(token, "nsubj", "csubj")
    if subject is None and token.dep_ == "conj":
        subject = _child(token.head, "nsubj")
    return subject


def _noun(token: Token | None) -> TextRange | None:
    if token is None:
        return None
    start = min(
        [token.i]
        + [
            t.left_edge.i
            for t in token.lefts
            if t.dep_ in ("amod", "det", "compound", "poss", "nummod")
        ]
    )
    return _span(token.doc[start : token.i + 1])


def _modifier(sentence: Span, verb: Token | None, markers: set[str]) -> TextRange | None:
    for token in sentence:
        if token.lower_ not in markers:
            continue
        subtree = token.head if token.dep_ == "mark" else token
        if (
            verb is not None
            and subtree != verb
            and subtree.head != verb
            and verb not in subtree.ancestors
        ):
            continue
        end = min(subtree.right_edge.i + 1, sentence.end)
        return _span(sentence.doc[token.i : end])
    return None


def _roles_changed(source: Span | Doc, answer: Doc | Span, focus: Focus, *, paired: bool) -> bool:
    """Check grammatical roles, including passive by-phrases and coordinated actions."""
    for verb in source:
        if verb.pos_ != "VERB":
            continue
        actor = _actor(verb)
        recipients = {
            t.lemma_.casefold() for t in verb.children if t.dep_ in ("dative", "dobj", "nsubjpass")
        }
        recipients.update(
            t.lemma_.casefold()
            for prep in verb.children
            if prep.lower_ == "to"
            for t in prep.children
            if t.dep_ == "pobj"
        )
        for action in answer:
            if action.lemma_ != verb.lemma_ or action.pos_ != "VERB":
                continue
            candidate = _actor(action)
            if candidate is None:
                continue
            if (
                actor
                and actor.pos_ in ("PROPN", "NOUN")
                and actor.lemma_.casefold()
                in {
                    t.lemma_.casefold()
                    for t in action.children
                    if t.dep_ in ("dobj", "dative", "nsubjpass")
                }
                and actor.lemma_.casefold() != candidate.lemma_.casefold()
            ):
                return True
            if candidate.pos_ == "PRON":
                continue
            name = candidate.lemma_.casefold()
            if name in recipients and (not actor or name != actor.lemma_.casefold()):
                return True
            if (
                not paired
                and actor
                and actor.pos_ == "PROPN"
                and candidate.pos_ == "PROPN"
                and name != actor.lemma_.casefold()
                and focus not in ("cause", "purpose")
                and name not in {t.lemma_.casefold() for t in source if t.dep_ in ("conj", "nsubj")}
            ):
                return True
    return False


def _sequence_conflict(question: Doc, answer: Doc | Span, verb: Token | None) -> bool:
    """Normalize 'after X, Y' and 'Y after X' relative to the requested action."""
    expected = {t.lower_ for t in question if t.lower_ in ("before", "after")}
    if not expected and any(t.lower_ == "first" for t in question):
        expected = {"before"}
    if len(expected) != 1:
        return False
    wanted = next(iter(expected))
    targets = [t for t in answer if verb and t.lemma_ == verb.lemma_ and t.pos_ == "VERB"]
    for marker in answer:
        order = marker.lower_
        if order not in ("before", "after", "then"):
            continue
        if order == "then":
            if len(targets) != 1:
                continue
            actual = "after" if targets[0].i > marker.i else "before"
        else:
            branch = marker.head if marker.dep_ == "mark" else marker
            subordinate = len(targets) == 1 and branch in (targets[0], *targets[0].ancestors)
            actual = ("after" if order == "before" else "before") if subordinate else order
        if actual != wanted:
            return True
    return False


_LIMITS = re.compile(
    r"\b(?:at (?:least|most)|(?:less|more|fewer) than|under|over|nearly|almost|no more than)\b"
)
_CAUSAL_LINK = re.compile(
    r"\b(?:(?P<reason>as\s+a\s+result\s+of|caused\s+by|resulted\s+from)"
    r"|caused?|led to|resulted in|made|was the reason|as a result|therefore)\b",
    re.IGNORECASE,
)
_SPATIAL = (
    ("across", "same side"),
    ("opposite", "same side"),
    ("top of", "under"),
    ("behind", "in front of"),
)


def _qualifier_changed(source: str, answer: str, focus: Focus) -> bool:
    if focus == "quantity":
        if set(_LIMITS.findall(answer)) - set(_LIMITS.findall(source)):
            return True
        if re.search(r"\b(per|each|every) (day|week|month|hour)\b", source) and re.search(
            r"\b(entire|whole|total for)\b", answer
        ):
            return True
    if focus == "place":
        for a, b in _SPATIAL:
            if (a in source and b in answer and b not in source) or (
                b in source and a in answer and a not in source
            ):
                return True
    return False


def _effect_as_cause(
    marker: Span, complement: bool, effect: set[str], lemmatizer: Lemmatizer
) -> bool:
    """Compare the question with the cause governed by this connector."""
    head = marker[0]
    if complement:
        # In "X as a result of Y", Y is the cause, even if fronted.
        cause = marker[-1]
    elif head.lower_ in ("therefore", "as"):
        # Discourse connectors refer back to the preceding assertion.
        # Only consider its main predicate, never the whole answer prefix.
        if not marker.start:
            return False
        previous = marker.doc[marker.start - 1].sent
        root = previous.root
        return root.i < marker.start and root.lemma_ in effect
    else:
        # For "X caused Y" the cause is the grammatical subject. A
        # relative clause ("which caused ...") has its own subject.
        cause = _actor(head)
        if cause is None:
            return False
    if any(t.lemma_ in effect for t in cause.subtree):
        return True
    if cause.pos_ == "NOUN" and cause.lower_.endswith("ing"):
        # A nominalized action ("the band stopping") may retain its
        # surface form. Reuse the installed verb rules on an isolated token.
        from spacy.tokens import Doc

        action = Doc(cause.doc.vocab, words=[cause.text], pos=["VERB"])
        return lemmatizer(action)[0].lemma_ in effect
    return False


def _possible_reversal(
    question: Doc,
    source: Span,
    answer: Doc,
    verb: Token | None,
    focus: Focus,
    lemmatizer: Lemmatizer,
) -> bool:
    stated = _words(answer.text)
    original = _words(source.text)
    if focus == "sequence":
        # "After choosing a paddle, he fastened his jacket" is consistent
        # with "before entering the canoe". Compare the same reference event.
        events = {
            w.lemma_
            for link in question
            if link.lower_ in ("before", "after")
            for w in question[link.i + 1 :]
            if w.pos_ in ("NOUN", "PROPN", "VERB")
        }
        for claim in (answer, source):
            if events and not any(w.lemma_ in events for w in claim):
                continue
            if _sequence_conflict(question, claim, verb):
                return True
    if ("unless" in stated and "if" in original) or ("unless" in original and "if" in stated):
        return True
    if focus in ("cause", "purpose"):
        # If the action in the question becomes the cause of the evidence in
        # the answer, even a copied evidence phrase can be misleading.
        # A verb with a common noun reading (e.g. "practice") can be
        # tagged NOUN even as the head of a do-supported question.
        effect = {
            t.lemma_
            for t in question
            if t.pos_ == "VERB"
            or (t.dep_ == "ROOT" and any(c.dep_ == "aux" and c.lemma_ == "do" for c in t.children))
        }
        if any(t.dep_ == "neg" and t.head.lemma_ in effect for t in answer) and not any(
            t.dep_ == "neg" for t in question
        ):
            return True
        for link in _CAUSAL_LINK.finditer(answer.text):
            marker = answer.char_span(*link.span(), alignment_mode="expand")
            if marker and _effect_as_cause(marker, bool(link["reason"]), effect, lemmatizer):
                return True
        if "only after" in stated and "only after" not in original:
            return True
        if "before" in stated and "after" in _words(question.text):
            return True
    return _qualifier_changed(original, stated, focus)


def _changed_details(fact: Span, answer: Doc) -> bool:
    # A determiner like "his" can modify a new owner instead of the
    # original noun. Compare direct possessors, not just overlapping words.
    for noun in fact:
        owner = _child(noun, "poss")
        if owner is None:
            continue
        for token in answer:
            if token.lemma_ != noun.lemma_:
                continue
            new = _child(token, "poss")
            if new and new.pos_ in ("PROPN", "NOUN") and new.lemma_ != owner.lemma_:
                return True
    return False


def _changed_counts(fact: Span, answer: Doc) -> bool:
    # Check spelled cardinals that the numeric E4 guard cannot compare.
    # A different unit or a digit-vs-word conversion is not inferred here.
    for number in fact:
        if number.dep_ != "nummod" or not number.is_alpha:
            continue
        actual = {
            t.lower_
            for t in answer
            if t.dep_ == "nummod" and t.is_alpha and t.head.lemma_ == number.head.lemma_
        }
        if actual and number.lower_ not in actual:
            return True
    return False


def _date(sentence: Span, verb: Token | None) -> TextRange | None:
    """Associate a date or clock time with this action, not the next one."""
    for entity in sentence.ents:
        if entity.label_ not in ("DATE", "TIME") or _predicate(entity.root) != verb:
            continue
        prep = entity.root.head
        if prep.lower_ in ("in", "on", "at", "by") and prep.i == entity.start - 1:
            return _span(sentence.doc[prep.i : entity.end])
        return _span(entity)
    return None


class ContextParser:
    """One pinned, installed English parser per worker, inside the NLI lock."""

    def __init__(self):
        from importlib.metadata import version
        import spacy

        if version("en-core-web-sm") != "3.8.0" or version("spacy") != "3.8.21":
            raise ValueError("Unexpected English parser version")
        self.nlp = spacy.load("en_core_web_sm")
        self.lemmatizer = self.nlp.get_pipe("lemmatizer")

    def _role_reference(self, ref: Doc | Span, subjects: list[str], subject: str) -> Doc | Span:
        # A common question ("How many did each give?") applies to both.
        # Separate reciprocal assertions joined in one sentence when each
        # action has its own label, preserving case and grammatical subjects.
        if sum(token.pos_ == "VERB" for token in ref) < 2:
            return ref
        parts = _clauses(ref.text, subjects)
        matches = [c for c in parts if c.mentions(subject)]
        if len(parts) > 1 and len(matches) == 1:
            return self.nlp(matches[0].original, disable=["ner"])
        return ref

    def _documents(self, request: AssistanceRequest) -> tuple[Doc, Doc, Doc]:
        source = self.nlp(request.reading_material)
        question, answer = self.nlp.pipe([request.prompt, request.text], disable=["ner"])
        return question, source, answer

    def extract(self, request: AssistanceRequest) -> list[Observation]:
        return self._observe(request, *self._documents(request))

    def extract_with_dependencies(
        self, request: AssistanceRequest
    ) -> tuple[list[Observation], DependencyEvidence]:
        """Offline, opt-in capture. Only full original documents have valid global offsets."""
        from .reading_dependencies import DependencyEvidence

        docs = self._documents(request)
        return self._observe(request, *docs), DependencyEvidence.capture(request, *docs)

    def _observe(
        self, request: AssistanceRequest, question: Doc, source: Doc, answer: Doc
    ) -> list[Observation]:
        material = request.reading_material
        focus = _focus(request.prompt)
        points = request.rule.scoring_points
        subjects = [_words(p.subject) for p in points]
        clauses = _clauses(request.text, subjects)
        observations = []
        for point in points:
            anchors = _locate(material, point.evidence_phrases[0])
            missing = Observation(ReadingContext(focus=focus), ("source",))
            if len(anchors) != 1:
                observations.append(missing)
                continue
            anchor = anchors[0]
            fact = source.char_span(anchor.start, anchor.end, alignment_mode="expand")
            if not fact or fact.end > fact.sent.end or len(fact.sent.text) > 2000:
                observations.append(missing)
                continue
            sentence = fact.sent
            verb = _predicate(fact.root)
            actor = _actor(verb)
            obj = _child(verb, "dobj", "attr", "nsubjpass", "acomp")
            if obj is None:
                obj = next((t for t in fact if t.dep_ == "pobj"), None)
            context = ReadingContext(
                focus=focus,
                source=_span(sentence),
                anchor=anchor,
                subject=_noun(actor),
                action=_word(verb),
                object=_noun(obj),
                time=_modifier(
                    sentence, verb, {"when", "until", "before", "after", "during", "once", "then"}
                )
                or _date(sentence, verb),
                condition=_modifier(sentence, verb, {"if", "unless", "provided", "whenever"}),
                cause=_modifier(sentence, verb, {"because", "since", "so", "therefore"}),
            )
            risks: list[Risk] = []
            if point.subject:
                labels = _locate(sentence.text, point.subject)
                if not labels:
                    risks.append("ownership")
                elif (
                    actor
                    and actor.pos_ == "PROPN"
                    and actor.lower_ not in _words(point.subject).split()
                    and any(
                        actor.lower_ in _words(other.subject).split()
                        for other in points
                        if other is not point
                    )
                ):
                    risks.append("ownership")
            paired = len(points) > 1
            # Counts and modifiers belong to one assertion. Reuse E4's
            # attribution boundaries, without dropping the named actor for
            # syntactic role analysis.
            claim = role_claim = answer
            role_source, role_question = sentence, question
            if paired:
                owned, error = _owned_fact(point, points, clauses)
                if error:
                    # A missing or ambiguous assertion cannot supply roles
                    # for this point. Never borrow the other point's action.
                    observations.append(Observation(context, (*risks, "ownership")))
                    continue
                claim = self.nlp(owned)
                subject = _words(point.subject)
                original = next(c.original for c in clauses if c.mentions(subject))
                # Limit the comparison to the owned verbs but preserve
                # the dependency link to any shared actor outside the span.
                start = answer.text.index(original)
                role_claim = answer.char_span(start, start + len(original), alignment_mode="expand")
                role_source = self._role_reference(sentence, subjects, subject)
                role_question = self._role_reference(question, subjects, subject)
            if (
                _roles_changed(role_source, role_claim, focus, paired=paired)
                or _roles_changed(role_question, role_claim, focus, paired=paired)
                or (not paired and _roles_changed(question, sentence, focus, paired=False))
            ):
                risks.append("role")
            if _changed_details(fact, claim):
                risks.append("entity")
            if _changed_counts(fact, claim) and not any(
                _contains(_words(claim.text), ref) for ref in point.phrases
            ):
                risks.append("quantity")
            if _possible_reversal(question, sentence, claim, verb, focus, self.lemmatizer):
                risks.append("context")
            observations.append(Observation(context, tuple(risks)))
        return observations
