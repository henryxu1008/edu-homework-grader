"""Independent, span-cited numerical event projections and role graph comparison.

The interrogative has an unbound value. It cannot provide any missing edge to
either statement. Ontology and AMR suggestions are never proof of equality.
"""

from __future__ import annotations
from dataclasses import dataclass, asdict, replace
from fractions import Fraction
import networkx as nx
from lemminflect import getAllInflections
from kernel_heads import ancestors
from capture_multifact_syntax import _validate
from edu_grader.reading_quantities import inspect_quantities
from edu_grader.reading_amounts import _rate
from operand_evidence import _operator
from path_frames import _tokens
from relation_paths import Document, Span
from triad_claims import claims, _event, _asserted
from triad_match import digest

SCHEMA = "reading-kernel-v1"


@dataclass(frozen=True)
class Argument:
    role: str
    identity: tuple[str, ...]
    span: Span


@dataclass(frozen=True)
class Frame:
    kind: str
    predicate: str
    pivot: Span
    arguments: tuple[Argument, ...]
    amount: Span | None = None
    value: str | None = None
    direction: int = 0
    tense: str = ""


def _nominal(doc, span):
    return tuple(
        doc.literal(doc.span([i])).casefold()
        for i in _tokens(doc, span)
        if doc.tokens[i]["dep"] != "det"
    )


def timed(doc, frame):
    if not frame:
        return None
    (head,) = _tokens(doc, frame.pivot)
    v = next(
        (i for i in ancestors(doc, head) if doc.tokens[i]["pos"] in {"VERB", "AUX"}),
        None,
    )
    if v is None:
        return None
    aux = doc.find(v, {"aux", "auxpass"})
    if len(aux) > 1:
        return None
    i = aux[0] if aux else v
    forms = getAllInflections(doc.tokens[i]["lemma"].casefold(), upos="VERB")
    surface = doc.literal(doc.span([i])).casefold()
    types = {
        tense
        for tag, tense in (("VBD", "past"), ("VBP", "present"), ("VBZ", "present"))
        if surface in forms.get(tag, ())
    }
    if len(types) != 1:
        return None
    return replace(frame, tense=next(iter(types)))


def _shape(text):
    # Probe only the dimension of an interrogative nominal. Discard the
    # sentinel magnitude immediately. It never enters either assertion.
    raw = "1 " + text
    reading = inspect_quantities(raw, raw)
    if reading.result != "equivalent" or len(reading.actual) != 1:
        return None
    a = reading.actual[0]
    if (
        a.kind == "measure"
        and a.complement
        and (not a.referent or a.complement[:1] != ("of",))
    ):
        return None
    if a.kind == "count" and not a.referent or a.kind not in ("count", "measure"):
        return None
    return (a.unit, *a.referent)


def _query(doc):
    if len(doc.sentences) != 1 or not doc.text.rstrip().endswith("?"):
        return None
    tokens = doc.tokens
    (v,) = [i for i, t in enumerate(tokens) if t["dep"] == "ROOT"]
    verb = tokens[v]["lemma"]
    ev = _event(doc, v)
    if (
        not ev
        or ev.negated
        or ev.actor is None
        or any(
            t["dep"] in {"neg", "conj", "cc", "relcl", "ccomp", "xcomp"} for t in tokens
        )
    ):
        return None
    # Account for every modifier. A different source, date or recipient
    # cannot disappear during normalization.
    seen = {v}
    args = []
    for i, t in enumerate(tokens):
        if t["dep"] == "punct" and i == len(tokens) - 1:
            seen.add(i)
        if t["dep"] == "aux" and t["lemma"] == "do" and t["head"] == v:
            seen.add(i)
        if t["dep"] == "det" and t["lemma"] in {"the", "a", "an"}:
            seen.add(i)

    def nominal(key, i):
        span = doc.mention(i)
        if not span:
            return False
        ids = _tokens(doc, span)
        if any(
            j != i and tokens[j]["dep"] not in {"amod", "compound", "flat"} for j in ids
        ):
            return False
        seen.update(ids)
        args.append(Argument(key, _nominal(doc, span), span))
        return True

    if not nominal("owner", ev.actor):
        return None
    if (
        len(ev.objects) == 1
        and tokens[ev.objects[0]]["lemma"] == "what"
        and tokens[ev.objects[0]]["dep"] == "dobj"
    ):
        if (
            seen | set(ev.objects) != set(range(len(tokens)))
            or tokens[v]["pos"] != "VERB"
        ):
            return None
        return Frame("object", verb, doc.span([v]), tuple(args))
    how = [i for i, t in enumerate(tokens) if t["lemma"] == "how"]
    if len(how) != 1:
        return None
    wh = tokens[how[0]]["head"]
    seen.update((how[0], wh))
    modifier = tokens[wh]["lemma"]
    noun = tokens[wh]["head"]

    def requested():
        if tokens[noun]["pos"] != "NOUN":
            return None
        ids = [
            noun,
            *[i for i in doc.find(noun, {"amod", "compound", "flat"}) if i != wh],
        ]
        span = doc.span(ids)
        if set(_tokens(doc, span)) != set(ids):
            return None
        seen.update(ids)
        return span

    sign = 0
    if verb == "be":
        ops = [(i, _operator(doc, i)) for i in doc.children[v] if _operator(doc, i)[1]]
        if len(ops) != 1:
            return None
        op, (axes, sign, ref) = ops[0]
        if len(axes) != 1 or not nominal("baseline", ref):
            return None
        seen.add(op)
        if modifier == "far" and noun == op:
            item = doc.span([wh])
            shape = ("meter",)
        elif modifier == "many" and tokens[noun]["head"] == op:
            item = requested()
            shape = item and _shape(doc.literal(item))
        else:
            return None
        if not shape or len(shape) != 1 or not shape[0]:
            return None
        kind = "delta"
        verb = axes[0]
        pivot = doc.span([op])
    else:
        if (
            modifier not in {"many", "much"}
            or ev.objects != (noun,)
            or tokens[noun]["dep"] not in {"dobj", "obj"}
        ):
            return None
        item = requested()
        if not item:
            return None
        pivot = doc.span([v])
        for prep, target in ev.links:
            marker = tokens[prep]["lemma"] if prep is not None else "to"
            if prep is not None:
                seen.add(prep)
            if marker == "to":
                if not nominal("recipient", target):
                    return None
            elif (
                marker == "of"
                and tokens[prep]["head"] == noun
                and noun + 1 == prep
                and prep + 1 == target
            ):
                seen.add(target)
                item = (item[0], tokens[target]["end"])
            elif marker == "per":
                span = doc.span([target])
                denom = _shape(doc.literal(span))
                if not denom or doc.children[target]:
                    return None
                seen.add(target)
                args.append(Argument("denominator", denom, span))
            else:
                return None
        shape = _shape(doc.literal(item))
        if not shape:
            return None
        kind = (
            "rate"
            if any(a.role == "denominator" for a in args)
            else ("measure" if shape[0] else "count")
        )
    args.append(Argument("item", shape, item))
    if len({a.role for a in args}) != len(args) or seen != set(range(len(tokens))):
        return None
    return Frame(kind, verb, pivot, tuple(args), direction=sign)


def _statement(doc, c):
    if c.owner_marker:
        return None
    predicate = doc.tokens[_tokens(doc, c.predicate)[0]]["lemma"]
    pivot = c.predicate
    args = [Argument("owner", _nominal(doc, c.owner), c.owner)]
    for name, span in (("baseline", c.baseline), ("recipient", c.recipient)):
        if span:
            args.append(Argument(name, _nominal(doc, span), span))
    if c.denominator:
        args.append(
            Argument(
                "denominator",
                (c.denominator_unit, *c.denominator_referent),
                c.denominator,
            )
        )
    if c.kind == "delta":
        if len(c.axes) != 1 or not c.direction or not c.operator:
            return None
        pivot = c.operator
        predicate = c.axes[0]
    if c.kind == "rate" and not c.denominator:
        return None
    # Preserve the whole argument citation even where the numerical value
    # and the unit occupy different token intervals.
    args.append(Argument("item", (c.unit, *c.referent), c.argument))
    return Frame(
        c.kind, predicate, pivot, tuple(args), c.anchor, c.magnitude, c.direction
    )


def _simple(doc):
    """A fully covered transitive event. Preserve the nominal subtree as
    one argument, including its material and denominator if both occur."""
    if len(doc.sentences) != 1:
        return None
    ids = doc.sentences[0]
    if not _asserted(doc, ids):
        return None
    t = doc.tokens
    (v,) = [i for i in ids if t[i]["dep"] == "ROOT"]
    ev = _event(doc, v)
    if not ev or t[v]["pos"] != "VERB" or ev.actor is None or len(ev.objects) != 1:
        return None
    (obj,) = ev.objects
    actor = doc.mention(ev.actor)
    if (
        not actor
        or t[ev.actor]["dep"] != "nsubj"
        or t[obj]["dep"] != "dobj"
        or t[obj]["pos"] not in {"NOUN", "PROPN"}
    ):
        return None
    args = [Argument("owner", _nominal(doc, actor), actor)]
    seen = {v, *_tokens(doc, actor)}
    for i in ids:
        if t[i]["dep"] == "det" and t[i]["lemma"] in {"the", "a", "an"}:
            seen.add(i)
        if i == ids[-1] and t[i]["dep"] == "punct":
            seen.add(i)
    if not ev.counts and not ev.links:
        theme = doc.mention(obj)
        if not theme or set(ids) != seen | set(_tokens(doc, theme)):
            return None
        args.append(Argument("item", _nominal(doc, theme), theme))
        return Frame("object", t[v]["lemma"], doc.span([v]), tuple(args))
    if len(ev.counts) != 1 or len(ev.links) != 2:
        return None
    n, _ = ev.counts[0]
    if t[n]["pos"] != "NUM" or doc.children[n]:
        return None
    pairs = {t[p]["lemma"]: (p, x) for p, x in ev.links if p is not None}
    if set(pairs) != {"per", "of"}:
        return None
    prep, material = pairs["of"]
    per, denom = pairs["per"]
    if (
        not n < obj < prep < material < per < denom
        or t[prep]["head"] != obj
        or doc.children[denom]
        or doc.children[material]
        or n + 1 != obj
        or set(ids) != seen | {n, obj, prep, material, per, denom}
    ):
        return None
    raw = doc.literal(doc.span([n, denom]))
    check = inspect_quantities(raw, raw)
    pair = _rate(check.actual)
    if check.result != "equivalent" or not pair:
        return None
    top, bottom = pair
    if top.kind != "measure" or not top.referent:
        return None
    args.extend(
        (
            Argument("item", (top.unit, *top.referent), doc.span([n, material])),
            Argument("denominator", (bottom.unit, *bottom.referent), doc.span([denom])),
        )
    )
    return Frame(
        "rate",
        t[v]["lemma"],
        doc.span([v]),
        tuple(args),
        doc.span([n]),
        str(top.value / bottom.value),
    )


def segments(doc):
    """Keep independently witnessed facts even in a partially read passage."""
    parsed = claims(doc)
    frames = []
    missing = []
    for ids in doc.sentences.values():
        sentence = doc.span(ids)
        local = [_statement(doc, c) for c in parsed if c.sentence == sentence]
        if not local:
            # Re-index only dependency heads. All text citations stay global.
            tokens = [
                dict(
                    doc.tokens[i], sent=0, head=doc.tokens[i]["head"] - ids[0], extra=[]
                )
                for i in ids
            ]
            local = [_simple(Document(doc.text, tokens, doc.frames))]
        local = [timed(doc, frame) for frame in local]
        if not all(local):
            missing.append(sentence)
        frames.extend(x for x in local if x)
    return tuple(frames), missing


def graph(frame):
    """A directed star with distinct typed edges, including co-referent endpoints."""
    g = nx.DiGraph()
    g.add_node(0, label=("predicate", frame.kind, frame.predicate, frame.tense))
    for i, a in enumerate(frame.arguments, 1):
        g.add_node(i, label=("argument", *a.identity))
        g.add_edge(0, i, role=a.role)
    return g


def aligned(query, statement):
    # Value and polarity are intentionally invisible during alignment.
    return nx.is_isomorphic(
        graph(query),
        graph(statement),
        node_match=nx.algorithms.isomorphism.categorical_node_match("label", None),
        edge_match=nx.algorithms.isomorphism.categorical_edge_match("role", None),
    )


def _orient(q, frame):
    if q.kind == "object" and frame.kind == "object":
        skeleton = replace(
            frame, arguments=tuple(x for x in frame.arguments if x.role != "item")
        )
        return frame if aligned(q, skeleton) else None
    if aligned(q, frame):
        return frame
    # Only an oriented vertical length difference has a reversal witness
    # here. Containment, sequence and other contrasts are not invertible.
    if (
        q.kind == frame.kind == "delta"
        and frame.direction
        and q.predicate == "above"
        and any(
            arg.role == "item" and arg.identity == ("meter",) for arg in q.arguments
        )
    ):
        roles = {"owner": "baseline", "baseline": "owner"}
        inverted = replace(
            frame,
            direction=-frame.direction,
            arguments=tuple(
                replace(x, role=roles.get(x.role, x.role)) for x in frame.arguments
            ),
        )
        if aligned(q, inverted):
            return inverted
    return None


def decide(q, s, a):
    if not q:
        return "insufficient", "question_unbound"
    if not s:
        return "insufficient", "source_incomplete"
    if len(a) != 1:
        return "insufficient", "answer_incomplete"
    # A narrower subevent and a total may have different argument sets.
    # Check for competing subjects/events before dropping extra restrictions.
    owners = {a.identity for a in q.arguments if a.role == "owner"}
    competing = [
        x
        for x in s
        if x.predicate == q.predicate
        and any(
            a.identity in owners and a.role in {"owner", "baseline"}
            for a in x.arguments
        )
    ]
    if len(competing) > 1:
        return "insufficient", "source_ambiguous"
    candidates = [f for x in s if (f := _orient(q, x))]
    if len(candidates) != 1:
        return "insufficient", "source_ambiguous" if candidates else "source_roles"
    left, right = candidates[0], _orient(q, a[0])
    if not right:
        return "insufficient", "answer_roles"
    if q.kind == "object":
        return (
            ("equivalent", "same_object")
            if aligned(left, right)
            else ("insufficient", "other_object")
        )
    if q.kind == "delta" and (
        not left.direction or not right.direction or left.direction != q.direction
    ):
        return "insufficient", "baseline_or_direction"
    if not left.value or not right.value:
        return "insufficient", "value_unbound"
    same = (
        Fraction(left.value) == Fraction(right.value)
        and left.direction == right.direction
    )
    return (
        ("equivalent", "same_relation")
        if same
        else ("conflict", "different_quantity_or_sign")
    )


def evaluate(question: Document, source: Document, answer: Document):
    for doc in (question, source, answer):
        _validate(doc.text, doc.tokens, enhanced=True)
    q = timed(question, _query(question))
    s, source_gaps = segments(source)
    a, answer_gaps = segments(answer)
    state, reason = decide(q, () if source_gaps else s, () if answer_gaps else a)
    return dict(
        schema=SCHEMA,
        action="teacher_review",
        question_sha256=digest(question.text),
        source_sha256=digest(source.text),
        answer_sha256=digest(answer.text),
        question=asdict(q) if q else None,
        source=list(map(asdict, s)),
        answer=list(map(asdict, a)),
        source_gaps=source_gaps,
        answer_gaps=answer_gaps,
        state=state,
        reason=reason,
    )
