"""Source and answer are projected separately. This is a review-only trace."""

from dataclasses import asdict
from hashlib import sha256
from fractions import Fraction

from edu_grader.reading_assignment import assign
from path_graph import _terms, inside, _numbers
from path_frames import _tokens
from triad_claims import claims, terminal
from triad_question import focus
from triad_offsets import probe
from triad_routes import complete_roles, extend

SCHEMA = "reading-triad-v1"


def digest(text):
    return sha256(text.encode()).hexdigest()


def _single(question, source, observations):
    """One literal participant in both documents. Never use the student's text."""
    if any(t["dep"] in {"cc", "conj"} for t in question.tokens):
        return ()
    spans = set()
    for claim in observations:
        words = _terms(source, claim.owner)
        for i, t in enumerate(question.tokens):
            mention = question.mention(i)
            if mention and words and _terms(question, mention) == words:
                spans.add(mention)
    return tuple(spans) if len(spans) == 1 else ()


def _owners(doc, observations, signatures):
    """Match by identity alone. Retain duplicates as ambiguous even at equal amounts."""
    edges = []
    for pos, query in enumerate(signatures):
        rivals = set().union(*(s for j, s in enumerate(signatures) if j != pos))
        row = []
        for observation in observations:
            words = _terms(doc, observation.owner)
            row.append(1 if words & query and not words & rivals else None)
        edges.append(row)
    return assign(edges)


def _identity(question, pair):
    terms = [_terms(question, span) for span in pair]
    return [
        a - set().union(*(b for j, b in enumerate(terms) if j != i))
        for i, a in enumerate(terms)
    ]


def prepare(question, source, frames, clusters, lexicon, links):
    observations = claims(source)
    pair = focus(question) or _single(question, source, observations)
    signatures = _identity(question, pair)
    paths = [None] * len(pair)
    if len(pair) == 2:
        owners = tuple(question.literal(s) for s in pair)
        if owners[0].casefold() != owners[1].casefold():
            paths = extend(
                question.text, source, owners, frames, clusters, lexicon, links
            )
    targets = []
    for i, decision in enumerate(_owners(source, observations, signatures)):
        route = paths[i] and paths[i]["path"]
        direct = decision.index
        state = decision.state
        if route:
            end = route["steps"][-1]
            anchor = tuple(route["observation"]["anchor"])
            if not any(o.anchor == anchor for o in observations):
                cited = terminal(source, route)
                if cited:
                    observations.append(cited)
            hits = [
                j
                for j, o in enumerate(observations)
                if o.anchor == anchor
                and tuple(end["predicate"]) == o.predicate
                and (inside(o.owner, end["source"]) or inside(end["source"], o.owner))
            ]
            if (
                len(hits) == 1
                and decision.state != "ambiguous"
                and direct in (None, hits[0])
            ):
                direct = hits[0]
                state = "via_path"
            else:
                direct = None
                state = "unbound_terminal"
        elif paths[i] and paths[i]["retrieval"] not in ("missing", "retrieved"):
            direct = None
            state = "ambiguous"
        targets.append(dict(focus=pair[i], path=paths[i], source=direct, state=state))
    # A single observation cannot fill both slots, even via different proofs.
    if (
        len(targets) == 2
        and targets[0]["source"] is not None
        and targets[0]["source"] == targets[1]["source"]
    ):
        for t in targets:
            t.update(source=None, state="ambiguous")
    record = dict(
        question_sha256=digest(question.text),
        source_sha256=digest(source.text),
        targets=targets,
        frames=list(map(asdict, frames)),
        claims=list(map(asdict, observations)),
    )
    return record, signatures, observations


def _surface(doc, span):
    return doc.literal(span).casefold() if span else None


def _name(doc, span):
    return tuple(
        doc.tokens[i]["lemma"].casefold()
        for i in _tokens(doc, span)
        if doc.tokens[i]["pos"] not in {"DET", "PUNCT"}
    )


def compare(source, left, answer, right, *, same_sense=False):
    """Compare a single typed quantity only after independent identity matching.

    Even a match is not a correctness judgment. Question intent, support
    and unobserved facts still require independent teacher review.
    """
    if (
        left.kind != right.kind
        or left.unit != right.unit
        or left.referent != right.referent
    ):
        return "different_dimension"
    for field in ("predicate", "recipient", "owner_marker", "baseline"):
        if same_sense and field == "predicate":
            continue
        if _surface(source, getattr(left, field)) != _surface(
            answer, getattr(right, field)
        ):
            return "different_frame"
    if left.owner_marker and _surface(source, left.subject) != _surface(
        answer, right.subject
    ):
        return "different_frame"
    if left.kind == "rate" and (left.denominator_unit, left.denominator_referent) != (
        right.denominator_unit,
        right.denominator_referent,
    ):
        return "different_dimension"
    if left.kind == "delta":
        if (
            not left.baseline
            or not right.baseline
            or not left.direction
            or not right.direction
            or len(set(left.axes) & set(right.axes)) != 1
        ):
            return "different_frame"
        if left.direction != right.direction:
            return "different_direction"
        if _surface(source, left.operator) != _surface(answer, right.operator):
            return "different_frame"
    return (
        "same_quantity"
        if Fraction(left.magnitude) == Fraction(right.magnitude)
        else "different_quantity"
    )


def _shared_verb(query, source, s, answer, a, verbs):
    """A lexical probe independently gated by the question, not an entailment."""

    def sense(doc, predicate):
        (i,) = _tokens(doc, predicate)
        token = doc.tokens[i]
        if token["pos"] == "VERB":
            return verbs.get(token["lemma"].casefold())
        return None

    value = sense(source, s.predicate)
    if (
        value
        and value == sense(answer, a.predicate)
        and any(
            t["pos"] == "VERB" and verbs.get(t["lemma"].casefold()) == value
            for t in query.tokens
        )
    ):
        return value
    return None


def _answer_roles(doc):
    """Keep partial frames apart from strictly typed observations.

    A subject can govern several quantities. Do not select one by number.
    """
    frames = list(complete_roles(doc))
    evidence = []
    for index, f in enumerate(frames):
        subjects = [a for a in f.args if a.role in {"nsubj", "nsubjpass"}]
        if len(subjects) != 1:
            continue
        anchors = [
            (a.span, anchor)
            for a in f.args
            if a not in subjects
            for anchor in _numbers(doc, _tokens(doc, a.span))
        ]
        if len(anchors) == 1:
            evidence.append((index, subjects[0].span, *anchors[0]))
    return frames, evidence


def project(question, source, prepared, answer, verbs=None):
    record, signatures, left = prepared
    if (
        record["question_sha256"] != digest(question.text)
        or record["source_sha256"] != digest(source.text)
        or record["claims"] != list(map(asdict, left))
    ):
        raise ValueError("Mismatched source or question")
    right = claims(answer)
    frames, roles = _answer_roles(answer)
    matching = _owners(answer, right, signatures)
    bound = {m.index for m in matching if m.index is not None}
    seen = {o.sentence for o in right}
    whole = (
        bool(right) and len(seen) == len(answer.sentences) and len(bound) == len(right)
    )
    results = []
    for i, decision in enumerate(matching):
        target = record["targets"][i]
        ref = target["source"]
        selected = decision.index
        state = "unresolved"
        qwords = _name(question, target["focus"])
        answer_identity = (
            selected is not None and _name(answer, right[selected].owner) == qwords
        )
        source_identity = ref is not None and (
            target["state"] == "via_path" or _name(source, left[ref].owner) == qwords
        )
        local = [
            dict(frame=j, owner=owner, argument=arg, anchor=num)
            for j, owner, arg, num in roles
            if _name(answer, owner) == qwords
        ]
        sense = None
        lexical = "unresolved"
        if source_identity and answer_identity and whole:
            state = compare(source, left[ref], answer, right[selected])
            if state == "different_frame" and verbs:
                sense = _shared_verb(
                    question, source, left[ref], answer, right[selected], verbs
                )
                if sense:
                    lexical = compare(
                        source, left[ref], answer, right[selected], same_sense=True
                    )
        role = local[0] if len(local) == 1 else None
        path = target.get("path")
        offset = probe(
            question,
            target["focus"],
            source,
            path and path["path"],
            answer,
            frames,
            role,
        )
        results.append(
            dict(
                source=ref,
                answer=selected,
                source_identity=source_identity,
                answer_identity=answer_identity,
                answer_role=role,
                relative_measure=offset,
                shared_verb_sense=sense,
                lexical_probe=lexical,
                answer_state=decision.state,
                observation=state,
            )
        )
    return dict(
        version=SCHEMA,
        question_sha256=record["question_sha256"],
        source_sha256=record["source_sha256"],
        answer_sha256=digest(answer.text),
        answer_claims=list(map(asdict, right)),
        answer_frames=list(map(asdict, frames)),
        statements_accounted=whole,
        slots_filled=bool(signatures) and len(bound) == len(signatures),
        slots=results,
        action="teacher_review",
    )
