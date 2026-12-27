"""Independent offline review proposals. No access to labels or to existing scores."""

from __future__ import annotations

from dataclasses import dataclass, replace

from .reading import _contains, _words
from .reading_multifact_extraction import Observation, extract
from .reading_multifact_links import aliases, grounded
from .reading_multifacts import Fact, Verdict, compare
from .reading_quantities import inspect_quantities


@dataclass(frozen=True)
class Target:
    owner: str
    reference: str
    citations: tuple[str, ...]
    eligible: bool
    answer_quote: str | None = None


@dataclass(frozen=True)
class Proposal:
    verdict: Verdict
    path: tuple[int, ...] = ()


def _names(target: Target, question: str, rivals: tuple[str, ...], syntax) -> set[str]:
    name = _words(target.owner).removeprefix("the ")
    if not name or not _contains(_words(question), name):
        return set()
    forms = {name, *aliases(name, target.citations, syntax, rivals=rivals)}
    # For coordinated noun phrases with the same head, only their distinct
    # explicit modifiers can identify an elliptical mention.
    prefix, _, head = name.rpartition(" ")
    if (
        prefix
        and rivals
        and all(
            n.endswith(" " + head)
            and _contains(_words(question), _words(n))
            and not _contains(_words(n), prefix)
            for n in rivals
        )
    ):
        forms.add(prefix)
    return forms


def _mentions(text, tokens, ob: Observation):
    """Preserve the whole role or oblique noun phrase, never an arbitrary substring."""
    local = [i for i, t in enumerate(tokens) if ob.span[0] <= t["start"] < ob.span[1]]
    names = {ob.fact.owner: "subject"} if ob.fact.owner else {}
    for i in local:
        t = tokens[i]
        if t["dep"] != "pobj" or tokens[t["head"]]["lemma"].casefold() not in {
            "to",
            "for",
            "on",
            "at",
        }:
            continue
        # Exclude modifiers that would change a referent or direction.
        deps = [j for j in local if tokens[j]["head"] == i and j != i]
        if any(
            tokens[j]["dep"] not in {"det", "amod", "compound", "punct", "cc", "conj"} for j in deps
        ):
            continue
        phrase = sorted([i] + [j for j in deps if tokens[j]["dep"] in {"amod", "compound"}])
        role = tokens[t["head"]]["lemma"].casefold()
        for key in (
            " ".join(tokens[j]["lemma"].casefold() for j in phrase),
            " ".join(text[tokens[j]["start"] : tokens[j]["end"]].casefold() for j in phrase),
        ):
            if key in names and names[key] != role:
                return {}
            names[key] = role
    return names


def _role(question, tokens, owner):
    """Read the head of a literal requested noun phrase, following coordination."""
    words = _words(owner).split()
    hits = []
    for i, t in enumerate(tokens):
        start = i + 1 - len(words)
        if start < 0 or not words:
            continue
        if _words(question[tokens[start]["start"] : t["end"]]).split() != words:
            continue
        node = t
        while node["dep"] == "conj" and tokens[node["head"]] is not node:
            node = tokens[node["head"]]
        head = tokens[node["head"]]
        if node["dep"] == "nsubj":
            hits.append(("subject", head["lemma"].casefold() if head["pos"] == "VERB" else ""))
        elif node["dep"] == "pobj":
            hits.append((head["lemma"].casefold(), ""))
        elif node["dep"] in {"dobj", "obj"}:
            hits.append(("object", ""))
    return hits[0] if len(hits) == 1 else None


def _compatible(role, mentioned, candidates, competitors, observation):
    hits = candidates & mentioned.keys()
    if role is None or len(hits) != 1 or competitors & mentioned.keys():
        return False
    actual = mentioned[next(iter(hits))]
    requested, verb = role
    if requested == "object":
        # A measured flow may name its destination as an oblique role.
        # An oblique participant is never the actor of an active verb.
        return actual == "to" and not observation.fact.owner and " per " in observation.fact.amount
    return requested == actual and (not verb or observation.fact.action == verb)


def _material(reference: str, cited: str, tokens, ob: Observation) -> bool:
    """A unit alone cannot justify changing the substance it measures."""
    start = cited.casefold().find(reference.casefold())
    if start < 0:
        return False
    end = start + len(reference)
    units = {i for i, t in enumerate(tokens) if start <= t["start"] < end}
    preps = {
        i for i, t in enumerate(tokens) if t["head"] in units and t["lemma"].casefold() == "of"
    }
    objects = [i for i, t in enumerate(tokens) if t["head"] in preps and t["dep"] == "pobj"]
    if not objects:
        return not ob.fact.item
    if len(objects) != 1:
        return False
    item = objects[0]
    if any(
        t["head"] == item and t["dep"] in {"amod", "compound", "poss", "acl", "relcl", "conj"}
        for t in tokens
    ):
        return False
    return tokens[item]["lemma"].casefold() == ob.fact.item


def _verify_scope(reference: str, text: str, ob: Observation, cited: str, tokens) -> bool:
    """Do not collapse a comparison, role or count qualifier into a naked value."""
    proof = inspect_quantities(reference, reference)
    if proof.result != "equivalent":
        return False
    if any(v.kind == "measure" and not v.per for v in proof.expected) and not _material(
        reference, cited, tokens, ob
    ):
        return False
    # A rate already compares its numerator, denominator and referents.
    # Its normalized per-marker is structural, not a directional suffix.
    if len(proof.expected) == 2 and any(x.per for x in proof.expected):
        return all(not x.complement for x in proof.expected if x.per)
    if any(x.complement for x in proof.expected):
        # The claim must retain the ordered relation after the quantity. The
        # original text is used so a change in direction cannot be normalized away.
        tail = _words(text[ob.quantity[1] : ob.span[1]]).split()
        first = proof.expected[0]
        extra = first.complement
        start = 1 if first.kind == "measure" else 0
        if extra and tuple(tail[start : start + len(extra)]) != extra:
            return False
    return True


def propose(
    question: str, text: str, targets: list[Target], syntax, *, enhanced: bool
) -> tuple[list[Observation], list[Proposal]]:
    """Recheck only supported semantic findings held for ownership or quantity.

    A proposal can never replace a score or a model check. Point ordering,
    blocked reasons, reference values and prior awards do not select a partner.
    """
    tokens = syntax[text]
    observations = extract(text, tokens, enhanced=enhanced)
    names = []
    paths = []
    for i, t in enumerate(targets):
        others = tuple(p.owner for j, p in enumerate(targets) if j != i)
        names.append(_names(t, question, others, syntax) if others and all(others) else set())
        paths.append(
            grounded(t.owner, t.reference, t.citations, syntax, rivals=others) if names[-1] else ()
        )
    mentioned = [_mentions(text, tokens, o) for o in observations]
    scores = []
    for i, candidates in enumerate(names):
        competitors = set().union(*(n for j, n in enumerate(names) if i != j))
        role = _role(question, syntax[question], targets[i].owner)
        scores.append(
            [
                1.0 if _compatible(role, m, candidates, competitors, o) else None
                for m, o in zip(mentioned, observations, strict=True)
            ]
        )
    decisions = compare(
        [Fact(t.owner, "", "", t.reference) for t in targets],
        [o.fact for o in observations],
        scores,
    )
    result = []
    for t, decision, path, identities in zip(targets, decisions, paths, names, strict=True):
        if not t.eligible:
            decision = replace(decision, state="insufficient", reason="prior_guard")
        elif not t.owner or len(targets) < 2:
            decision = replace(decision, state="insufficient", reason="outside_named_pair")
        elif not identities:
            decision = replace(decision, state="insufficient", reason="question_identity")
        elif not path:
            decision = replace(decision, state="insufficient", reason="citation_path")
        elif decision.observation is not None:
            selected = observations[decision.observation]
            cited = t.citations[path[-1]]
            if t.answer_quote is not None and not _quoted(text, t.answer_quote, selected):
                decision = replace(decision, state="insufficient", reason="answer_quote")
            elif not _verify_scope(t.reference, text, selected, cited, syntax[cited]):
                decision = replace(decision, state="insufficient", reason="qualifier")
        result.append(Proposal(decision, path))
    return observations, result


def _quoted(text: str, quote: str, observation: Observation) -> bool:
    """The point's unique quote must authorize every borrowed span as well."""
    if not quote or text.count(quote) != 1:
        return False
    start = text.index(quote)
    end = start + len(quote)
    a, b = observation.span
    b = a + len(text[a:b].rstrip(" .,!?;"))
    return all(start <= i < j <= end for i, j in ((a, b), *observation.inherited))
