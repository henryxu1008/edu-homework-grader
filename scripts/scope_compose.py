"""Post-reveal, sentence-local composition. Preserve original document offsets."""

from dataclasses import asdict, replace
import networkx as nx
from capture_multifact_syntax import _validate
from kernel_graph import Argument, _nominal, decide
from edu_grader.reading import _DIRECTIONS
from kernel_views import _augment, _typed, assertion
from scope_bind import verify
from scope_roles import hypotheses
from scope_query import _view, _tree, _plan, plan, SCHEMA
from triad_match import digest


def _sentences(doc):
    _validate(doc.text, doc.tokens, enhanced=True)
    for ids in doc.sentences.values():
        (root,) = [i for i in ids if doc.tokens[i]["dep"] == "ROOT"]
        sentence = _view(doc, set(ids), root)
        # The intact sentence still has its enhanced edges. Only a real
        # structural edit discards them. Rebase them with the basic heads.
        for i, token in zip(ids, sentence.tokens, strict=True):
            token["extra"] = [[dep, h - ids[0]] for dep, h in doc.tokens[i]["extra"]]
        _validate(sentence.text, sentence.tokens, enhanced=True)
        yield sentence, list(ids)


def _crosses(doc):
    """A shared modifier cannot silently disappear when projecting a clause."""
    tree = _tree(doc)
    t = doc.tokens
    for j, token in enumerate(t):
        if token["dep"] != "conj":
            continue
        head = token["head"]
        parent = t[head]
        # _split projects coordinated objects and plan projects distributed
        # subjects. Only the attachment recreated in the new view can cross.
        nominal = (
            parent["dep"] in {"dobj", "nsubj"} and t[parent["head"]]["dep"] == "ROOT"
        )
        if (
            not nominal
            and parent["pos"] not in {"VERB", "AUX"}
            and parent["dep"] != "ROOT"
        ):
            continue
        right = nx.descendants(tree, j) | {j}
        for i, word in enumerate(t):
            for dep, target in word["extra"]:
                if (i in right) == (target in right):
                    continue
                if dep == "conj:and" and i == j and target == head:
                    continue
                if (
                    nominal
                    and i == j
                    and dep == parent["dep"]
                    and target == parent["head"]
                ):
                    continue
                if (
                    not nominal
                    and dep == "nsubj"
                    and word["dep"] == dep
                    and word["head"] == head
                    and target == j
                    and not doc.find(j, {"nsubj", "nsubjpass"})
                ):
                    continue
                return True
    return False


def _split(doc):
    """Split one dependency constituent, keeping both full subtrees.

    Only core nominal objects or independent predicates can be distributed.
    An elided subject needs an enhanced dependency from that same subject.
    """
    t = doc.tokens
    g = _tree(doc)
    joints = [i for i, x in enumerate(t) if x["dep"] == "conj"]
    if len(joints) != 1:
        return
    second = joints[0]
    first = t[second]["head"]
    cc = doc.one(first, "cc")
    if (
        cc is None
        or not first < cc < second
        or ["conj:and", first] not in t[second]["extra"]
        or t[cc]["lemma"] != "and"
    ):
        return
    (v,) = [i for i, x in enumerate(t) if x["dep"] == "ROOT"]
    shared = set()
    if t[-1]["dep"] == "punct" and doc.literal(doc.span([len(t) - 1])) in {"?", "."}:
        shared.add(len(t) - 1)
    omit = {cc}
    if t[cc - 1]["dep"] == "punct" and doc.literal(doc.span([cc - 1])) == ",":
        omit.add(cc - 1)
    branch = nx.descendants(g, second) | {second}
    left = set(g) - branch - omit - shared
    right = branch - shared
    edits = [{}, {}]
    roots = [v, v]
    if (
        t[first]["dep"] == "dobj"
        and t[first]["head"] == v
        and ["dobj", v] in t[second]["extra"]
    ):
        before = left & (nx.descendants(g, first) | {first})
        if max(before) >= cc or min(right) <= cc:
            return
        # Never let a PP under just one noun escape to the adjacent item.
        if doc.find(first, {"prep", "acl", "relcl"}) or doc.find(
            second, {"prep", "acl", "relcl"}
        ):
            return
        common = left - before
        if any(t[i]["dep"] == "prep" for i in common):
            return
        left = before | common
        right |= common
        edits[1][second] = (v, "dobj")
    elif first == v:
        if max(left) >= cc or min(right) <= cc:
            return
        subject = doc.one(v, "nsubj")
        if t[second]["pos"] == "VERB":
            roots[1] = second
            if not doc.find(second, {"nsubj", "nsubjpass"}):
                if subject is None or ["nsubj", second] not in t[subject]["extra"]:
                    return
                if doc.find(v, {"aux", "auxpass", "neg", "advmod", "prep"}):
                    return
                right |= nx.descendants(g, subject) | {subject}
                edits[1][subject] = (second, "nsubj")
        elif t[second]["pos"] == "NOUN" and subject is not None:
            # Gapped object with its own overt amount and parallel adjunct.
            obj = doc.one(v, "dobj")
            if (
                obj is None
                or not doc.find(obj, {"nummod"})
                or not doc.find(second, {"nummod"})
            ):
                return
            if any(
                i not in {subject, obj, cc, second}
                and t[i]["dep"] not in {"punct", "prep"}
                for i in doc.children[v]
            ):
                return
            first_pp = doc.find(v, {"prep"})
            second_pp = doc.find(second, {"prep"})
            if (
                len(first_pp) != 1
                or len(second_pp) != 1
                or t[first_pp[0]]["lemma"] != t[second_pp[0]]["lemma"]
            ):
                return
            right |= nx.descendants(g, subject) | {subject, v}
            edits[1][second] = (v, "dobj")
            edits[1][second_pp[0]] = (v, "prep")
        else:
            return
    else:
        return
    for ids, root, edit in zip((left, right), roots, edits, strict=True):
        edit.update({i: (root, "punct") for i in shared})
        view = _view(doc, ids | shared, root, edit)
        if view is None:
            return
        yield view, sorted(ids | shared)


def _factor(doc):
    """A governed oblique must be reproduced as a full, typed restriction."""
    t = doc.tokens
    (v,) = [i for i, x in enumerate(t) if x["dep"] == "ROOT"]
    pp = doc.one(v, "prep")
    if (
        pp is None
        or t[v]["pos"] != "VERB"
        or t[pp]["lemma"] in {"of", "per", "to", "by", "than"}
    ):
        return doc, (), list(range(len(t)))
    noun = doc.one(pp, "pobj")
    if (
        noun is not None
        and t[noun]["pos"] in {"NOUN", "PROPN"}
        and doc.children[pp] == [noun]
    ):
        branch = nx.descendants(_tree(doc), pp) | {pp}
        span = doc.span(branch)
        if (
            min(branch) == pp
            and max(branch) - pp + 1 == len(branch)
            and all(
                t[i]["dep"] in {"amod", "compound", "flat"}
                or t[i]["dep"] == "det"
                and t[i]["lemma"] in {"the", "a", "an"}
                for i in branch - {noun, pp}
            )
        ):
            rest = set(range(len(t))) - branch
            key = Argument(
                "oblique:" + t[pp]["lemma"],
                _nominal(doc, doc.span(branch - {pp})),
                span,
            )
            return _view(doc, rest, v), (key,), sorted(rest)
    return doc, (), list(range(len(t)))


def _question_parts(sentence):
    base = plan(sentence)
    if base.licensed:
        return [(sentence, list(range(len(sentence.tokens))))]
    branches = list(_split(sentence))
    if len(branches) == 2:
        return branches
    return [(sentence, list(range(len(sentence.tokens))))]


def questions(doc):
    slots = []
    allow = True
    kinds = []
    for sentence, global_ids in _sentences(doc):
        if _crosses(sentence):
            return _plan("shared_restriction", plan(doc).slots, False)
        parts = _question_parts(sentence)
        for part, local_ids in parts:
            core, extra, indices = (
                _factor(part)
                if len(parts) > 1 or len(doc.sentences) > 1
                else (part, (), list(range(len(part.tokens))))
            )
            current = plan(core)
            allow = allow and current.licensed
            kinds.append(current.kind)
            if extra and len(current.slots) != 1:
                return plan(doc)
            for slot in current.slots:

                def remap(i):
                    return global_ids[local_ids[indices[i]]] if i is not None else None

                args = (
                    tuple(_typed(doc, replace(slot.frame, arguments=extra)).arguments)
                    if extra and slot.frame
                    else ()
                )
                scope = (
                    tuple(global_ids[i] for i in local_ids)
                    if extra
                    else tuple(map(remap, slot.scope))
                )
                slots.append(
                    replace(
                        slot,
                        scope=scope,
                        frame=_augment(slot.frame, args),
                        **{
                            f: remap(getattr(slot, f))
                            for f in (
                                "governor",
                                "marker",
                                "focus",
                                "predicate",
                                "baseline",
                                "denominator",
                            )
                        },
                    )
                )
    if not allow:
        # A useful contrast can survive even when neither side is provable.
        # Keep the original heads when the split discarded a lexical distinction.
        original = plan(doc)
        if original.slots:
            return original
    return _plan(kinds[0] if len(kinds) == 1 else "composed", slots, allow)


def statements(doc):
    found = []
    gaps = []
    for sentence, ids in _sentences(doc):
        if _crosses(sentence):
            gaps.append(doc.span(ids))
            continue
        local, missing = assertion(sentence)
        if not missing:
            found.extend(_typed(doc, f) for f in local)
            continue
        parts = list(_split(sentence))
        if len(parts) != 2:
            parts = [(sentence, None)]
        for part, _ in parts:
            core, extra, _ = _factor(part)
            facts, missing = assertion(core)
            if missing or len(facts) != 1 or not (full := _augment(facts[0], extra)):
                gaps.append(doc.span(ids))
            else:
                found.append(_typed(doc, full))
    return found, gaps


def _disjoint(a, b):
    """Only explicit opposite relations with the same anchor can compete safely.

    Two different locations can be nested. Two time windows can overlap.
    """
    keys = {x.role: x.identity for x in a.arguments if x.role.startswith("oblique:")}
    for arg in b.arguments:
        if not arg.role.startswith("oblique:"):
            continue
        for name, entity in keys.items():
            markers = {name.split(":")[1], arg.role.split(":")[1]}
            if entity == arg.identity and any(
                markers == set(pair) for pair in _DIRECTIONS
            ):
                return True
    return False


def compare(query, sources, answers, initial):
    if not query.licensed or initial["reason"] != "incomplete_relation":
        return initial
    # Only remove competitors explicitly restricted along the same dimension.
    for item, slot in zip(initial["bindings"], query.slots, strict=True):
        if item["local_reason"] != "source_ambiguous":
            continue
        selected = sources[item["source"]["index"]]
        alternatives = [s for s in sources if not _disjoint(selected, s)]
        a = answers[item["answer"]["index"]]
        item["local_state"], item["local_reason"] = decide(
            slot.frame, alternatives, [a]
        )
    states = {r["local_state"] for r in initial["bindings"]}
    if "insufficient" not in states:
        conflict = "conflict" in states
        initial.update(
            state="conflict" if conflict else "equivalent",
            reason="different_value_or_direction" if conflict else "complete_alignment",
        )
    return initial


def project(q, s, a, vocabulary=None):
    query = questions(q)
    passage = statements(s)
    response = statements(a)
    result = compare(query, passage[0], response[0], verify(query, passage, response))
    return dict(
        schema=SCHEMA,
        question_sha256=digest(q.text),
        source_sha256=digest(s.text),
        answer_sha256=digest(a.text),
        query=asdict(query),
        evidence=hypotheses(q, query, vocabulary or {}),
        source=[asdict(f) for f in passage[0]],
        source_gaps=passage[1],
        answer=[asdict(f) for f in response[0]],
        answer_gaps=response[1],
        **result,
    )
