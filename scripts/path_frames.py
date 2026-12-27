"""Cited predicate frames. Preserve PropBank and dependency roles separately."""

from collections import Counter
from dataclasses import dataclass
import re

from event_evidence import locate
from relation_paths import Document, Span

_ROLE = re.compile(r"(?:[RC]-)?ARG-(?:\d+|M-[A-Z]+): (.+)")
_BOUNDARY = {"conj", "cc", "punct", "advcl", "ccomp", "xcomp", "relcl"}


def _joint(doc, i):
    return doc.tokens[i]["pos"] in {"NOUN", "PROPN", "PRON"} and bool(
        doc.find(i, {"conj", "cc"})
    )


@dataclass(frozen=True, order=True)
class Arg:
    span: Span
    role: str


@dataclass(frozen=True)
class Frame:
    line: int
    predicate: Span
    args: tuple[Arg, ...]
    origin: str
    discarded: int = 0


def _tokens(doc, span):
    return [
        i
        for i, t in enumerate(doc.tokens)
        if span[0] <= t["start"] < t["end"] <= span[1]
    ]


def _literal(doc, ids, phrase, pivot):
    # Reject hallucinations, repeated substrings and arguments extending into
    # another clause. A nominal conjunct may inherit an omitted verb only in
    # the separate enhanced-dependency pass.
    scope = doc.span(ids)
    local = locate(doc.literal(scope), phrase)
    if not local:
        return None
    span = tuple(x + scope[0] for x in local)
    words = _tokens(doc, span)
    if not words or doc.span(words) != span or pivot in words:
        return None
    if any(
        _joint(doc, w)
        or doc.tokens[w]["dep"] in _BOUNDARY
        or (
            doc.tokens[w]["dep"] in {"amod", "compound"}
            and doc.tokens[w]["head"] not in words
        )
        or doc.tokens[w]["pos"] == "VERB"
        for w in words
    ):
        return None
    # A literal phrase on the other side of a coordinated predicate
    # is not an argument of this one, even when the model repeats it.
    for w in words:
        seen = set()
        while w != pivot:
            token = doc.tokens[w]
            if w in seen or token["dep"] in _BOUNDARY or w not in ids:
                return None
            seen.add(w)
            w = token["head"]
    return span


def propbank(doc, requests, outputs):
    frames = []
    stats = Counter()
    for req, raw in zip(requests, outputs, strict=True):
        ids = doc.sentences[req["line"] - 1]
        (pivot,) = [i for i in ids if doc.span([i]) == tuple(req["predicate"])]
        stats["predicates"] += 1
        stats["empty"] += int(not raw.strip())
        if not doc.asserted(ids):
            stats["nonasserted"] += 1
            continue
        args = []
        parts = raw.strip().split(" | ") if raw.strip() else []
        for part in parts:
            match = _ROLE.fullmatch(part)
            span = _literal(doc, ids, match[1], pivot) if match else None
            if span is None:
                stats["discarded_arguments"] += 1
                continue
            args.append(Arg(span, part.partition(":")[0]))
        if len(args) >= 2 and len({a.span for a in args}) == len(args):
            frames.append(
                Frame(
                    req["line"],
                    tuple(req["predicate"]),
                    tuple(args),
                    "propbank",
                    len(parts) - len(args),
                )
            )
            stats["usable_frames"] += 1
    return frames, stats


def _branch(doc, root, excluded=()):
    stack = [root]
    nodes = set()
    while stack:
        i = stack.pop()
        if i in nodes:
            continue
        if _joint(doc, i):
            return None
        nodes.add(i)
        stack.extend(
            j
            for j in doc.children[i]
            if j not in excluded and doc.tokens[j]["dep"] not in _BOUNDARY
        )
    if len(nodes) == max(nodes) - min(nodes) + 1:
        return doc.span(nodes)
    return None


def dependency(doc: Document):
    """Local roles, including a distinct frame for an unambiguous gapped pair."""
    for line, ids in doc.sentences.items():
        if not doc.asserted(ids):
            continue
        for i in ids:
            t = doc.tokens[i]
            if t["pos"] not in {"VERB", "AUX"} or t["dep"] not in {
                "ROOT",
                "conj",
                "advcl",
            }:
                continue
            args = []
            preps = set()
            for child in doc.children[i]:
                dep = doc.tokens[child]["dep"]
                if dep not in {
                    "nsubj",
                    "nsubjpass",
                    "dobj",
                    "iobj",
                    "attr",
                    "acomp",
                    "prep",
                    "advmod",
                    "npadvmod",
                    "oprd",
                }:
                    continue
                span = _branch(doc, child)
                if span:
                    args.append(Arg(span, dep))
                    if dep == "prep":
                        preps.add(doc.tokens[child]["lemma"])
            if len(args) >= 2:
                yield Frame(line + 1, doc.span([i]), tuple(args), "syntax")
            for peer in doc.find(i, {"conj"}):
                p = doc.tokens[peer]
                if (
                    p["pos"] not in {"NOUN", "PROPN", "PRON"}
                    or ["conj:and", i] not in p["extra"]
                ):
                    continue
                marker = doc.one(peer, "prep")
                if (
                    marker is None
                    or doc.tokens[marker]["lemma"] not in preps
                    or doc.one(marker, "pobj") is None
                ):
                    continue
                a, b = _branch(doc, peer, {marker}), _branch(doc, marker)
                if a and b and a[1] <= b[0]:
                    yield Frame(
                        line + 1,
                        doc.span([i]),
                        (Arg(a, "conj:and"), Arg(b, "prep")),
                        "ellipsis",
                    )
