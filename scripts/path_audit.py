"""Post-retrieval diagnostics. Only this layer sees adjudicated paths or old citations."""

from collections import Counter, defaultdict
from itertools import permutations

from event_evidence import locate
from path_graph import build_graph, inside, owner_terms, propose
from relation_paths import Document


def _covers(step, gold):
    return (
        step["line"] == gold["line"]
        and tuple(step["predicate"]) == tuple(gold["predicate"])
        and (step["origin"] == "ellipsis") == gold["ellipsis"]
        and inside(gold["source"], step["source"])
        and inside(gold["target"], step["target"])
    )


def available(frames, edge):
    """A local parse can cover an edge even when its neighbours cannot be joined."""
    return any(
        _covers(
            dict(
                line=f.line,
                predicate=f.predicate,
                origin=f.origin,
                source=a.span,
                target=b.span,
            ),
            edge,
        )
        for f in frames
        if f.line == edge["line"]
        for a, b in permutations(f.args, 2)
        if a.span[1] <= b.span[0] or b.span[1] <= a.span[0]
    )


def compare(path, expected, rival):
    """Check passage coordinates, not normalized values. No claim of entailment."""
    number = path["observation"]["anchor"]
    want = expected["steps"]
    got = path["steps"]
    terminal = inside(number, want[-1]["target"])
    primary = (
        terminal
        and len(want) == len(got)
        and all(_covers(s, g) for s, g in zip(got, want, strict=True))
    )
    context = {c["line"] for c in path["context"]} - {s["line"] for s in got}
    support = set(expected["support"])
    return dict(
        terminal=terminal,
        rival_terminal=inside(number, rival["steps"][-1]["target"]),
        primary=primary,
        missing_support=bool(support - context),
        extra_support=bool(context - support),
        complete=primary and context == support,
    )


def _replay_steps(graph_data, signatures, slot, steps, outcome):
    """Find the first untraversable stage, never feed labels into retrieval."""
    if outcome.get("complete"):
        return "complete"
    if not all(outcome["coverage"]):
        return "local_frame"
    graph, roots, participants, numbers = graph_data
    layers = [{node for node in graph if _covers(vars(node), step)} for step in steps]
    if not all(layers):
        return "role_or_measurement_filter"
    reached = layers[0] & roots[slot]
    if not reached:
        return "owner_anchor"
    for layer in layers[1:]:
        linked = {
            node
            for node in layer
            if any(graph.has_edge(last, node) for last in reached)
        }
        if not linked:
            return "cross_sentence_link"
        reached = {
            node for node in linked if not participants[node] & signatures[1 - slot]
        }
        if not reached:
            return "competing_subject"
    if not any(len(numbers[s.target]) == 1 for s in reached):
        return "quantity_anchor"
    return "path_choice_or_support"


def gaps(docs, syntax, owners, frames, clusters, gold, outcomes):
    stages = Counter()
    linked = defaultdict(Counter)
    for key, material in docs.items():
        text = material["text"]
        doc = Document(text, syntax[text], {})
        signatures = owner_terms(doc, owners[key])
        groups = clusters[text]
        graph = build_graph(doc, frames[key], groups, signatures)
        for slot in (0, 1):
            expected = gold[key, slot]
            steps = expected["steps"]
            result = outcomes[key, slot]
            stage = _replay_steps(graph, signatures, slot, steps, result)
            result["stage"] = stage
            stages[stage] += 1
            # An optimistic upper bound for raw cluster coverage, before
            # guards. Spans may be nested. This is not a correctness rate.
            for left, right, kind in zip(
                steps[:-1], steps[1:], expected["joins"], strict=True
            ):
                a, b = left["target"], right["source"]
                shared = any(
                    (inside(x, a) or inside(a, x)) and (inside(y, b) or inside(b, y))
                    for group in groups
                    for x, y in permutations(group, 2)
                )
                linked[kind].update(joins=1, same_cluster=int(shared))
    return dict(stages=stages, cluster_overlap=dict(linked))


def evaluate(records, frames, gold):
    if records.keys() != gold.keys():
        raise ValueError("Missing path decisions")
    outcomes = {}
    counts = Counter(
        paths=len(gold),
        retrieved=0,
        terminal=0,
        rival_terminal=0,
        primary=0,
        complete=0,
        missing_support=0,
        extra_support=0,
    )
    by_join = defaultdict(Counter)
    for (key, slot), record in records.items():
        expected = gold[key, slot]
        paths = expected["steps"]
        coverage = [available(frames[key], step) for step in paths]
        counts.update(
            steps=len(paths),
            covered_steps=sum(coverage),
            all_steps=int(all(coverage)),
            support_required=int(bool(expected["support"])),
            question_mentions=int(record["question_mention"] is not None),
        )
        counts[record["retrieval"]] += 1
        path = record["path"]
        outcome = {}
        if path:
            outcome = compare(path, expected, gold[key, 1 - slot])
            counts.update({k: int(v) for k, v in outcome.items()})
            counts.update(
                parsed_quantities=int(bool(path["observation"]["amounts"])),
                local_differences=int(bool(path["observation"]["difference"])),
            )
        for kind in set(expected["joins"]):
            by_join[kind].update(paths=1, complete=int(outcome.get("complete", False)))
        outcomes[key, slot] = dict(coverage=coverage, **outcome)
    counts["complete_pairs"] = sum(
        all(outcomes[k, i].get("complete") for i in (0, 1)) for k in frames
    )
    return dict(counts=counts, paths_with_join=dict(by_join)), outcomes


def perturb(doc, owners, frames, clusters):
    """Permute slot order, then ablate all event frames from each cited sentence."""
    result = Counter()
    direct = list(propose(doc, owners, frames, clusters))
    flipped = list(propose(doc, owners[::-1], frames, clusters))
    for index, (route, status) in enumerate(direct):
        result.update(slots=1, stable=int((route, status) == flipped[1 - index]))
        if not route:
            continue
        for step in route.steps:
            remaining = [f for f in frames if f.line != step.line]
            alternative, _ = list(propose(doc, owners, remaining, clusters))[index]
            result.update(
                cuts=1,
                abstained=int(not alternative),
                rerouted_same=int(
                    bool(alternative and alternative.number == route.number)
                ),
                rerouted_other=int(
                    bool(alternative and alternative.number != route.number)
                ),
            )
    return result


def historical(history, docs, records, outcomes):
    """A source-side anchor cannot distinguish a correct answer from a swap."""
    totals = defaultdict(Counter)
    details = []
    for key, index, slot, group, source, _answer in history:
        citation = locate(docs[key]["text"], source)
        path = records[key, slot]["path"]
        complete = outcomes[key, slot].get("complete", False)
        covers = bool(
            path and citation and inside(path["observation"]["anchor"], citation)
        )
        totals[group].update(
            points=1,
            unique_quote=int(bool(citation)),
            retrieved=int(bool(path)),
            complete=int(complete),
            complete_with_anchor_in_quote=int(complete and covers),
        )
        details.append(
            dict(
                id=key,
                index=index,
                slot=slot,
                group=group,
                quote=citation,
                anchor_in_quote=covers,
                complete=complete,
            )
        )
    return dict(totals), details
