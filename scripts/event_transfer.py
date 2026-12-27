"""Offline agreement of extracted events with the frozen v10 contrast evidence.

Only a source observation corroborated by a complete event can reach assignment.
This measures conservative transfer to the old task, not independent model scores.
"""

from __future__ import annotations

from dataclasses import asdict, replace

from diagnose_multifacts import _matrix
from multifact_inputs import contrasts

from edu_grader.reading_multifact_extraction import extract
from edu_grader.reading_multifact_links import aliases
from edu_grader.reading_multifacts import Fact, compare
from edu_grader.reading_quantities import _UNITS_BY_NAME


def _surface(text, tokens, obs, value):
    """Return one exact token span inside the observation's own evidence."""
    spans = []
    for i, token in enumerate(tokens):
        start = token["start"]
        if not value or not text.startswith(value, start):
            continue
        end = start + len(value)
        for j in range(i, len(tokens)):
            t = tokens[j]
            if t["end"] > end or not (
                obs.span[0] <= t["start"] < obs.span[1]
                or (t["start"], t["end"]) in obs.inherited
            ):
                break
            if t["end"] == end:
                spans.append(tokens[i : j + 1])
                break
    return spans[0] if len(spans) == 1 else []


def _align(text, tokens, obs, event):
    """Use no rubric fields when grounding an event in its own source clause."""
    actor, action, amount, item, other = event
    if text[slice(*obs.quantity)] != amount:
        return None
    role = _surface(text, tokens, obs, actor)
    predicate = _surface(text, tokens, obs, action)
    obj = _surface(text, tokens, obs, item)
    if not role or len(predicate) != 1 or len(obj) != 1:
        return None
    owner, material, verb = obs.fact.identity
    if (
        not owner
        or actor.casefold().removeprefix("the ") != owner
        or predicate[0]["lemma"].casefold() != verb
        or predicate[0]["pos"] != "VERB"
    ):
        return None

    # The item can be the counted object or the explicit physical unit.
    # A substance and any conversion unit must come from the source observation.
    top, _, denominator = obs.fact.amount.partition(" per ")
    measured = item.casefold() in _UNITS_BY_NAME
    if measured:
        if top != f"{amount} {item}".casefold():
            return None
    elif obj[0]["lemma"].casefold() != material:
        return None

    adjunct = _surface(text, tokens, obs, other)
    # Do not silently drop a beneficiary or addressee. An omitted role
    # cannot license a more general event with the same actor and amount.
    companions = [
        token
        for token in tokens
        if obs.span[0] <= token["start"] < obs.span[1]
        and token["dep"] in {"dative", "iobj", "pobj", "obl"}
        and token["pos"] != "ADP"
    ]
    if any(t not in adjunct and t not in obj for t in companions):
        return None
    if denominator:
        if len(adjunct) != 1 or other.casefold() != denominator:
            return None
    elif other:
        # A second participant or time qualifier cannot silently disappear.
        if len(adjunct) != 1 or adjunct[0]["dep"] != "pobj":
            return None
        head = tokens[adjunct[0]["head"]]
        if head["pos"] != "ADP" or not obs.span[0] <= head["start"] < obs.span[1]:
            return None
        scope = f"{head['lemma']} {adjunct[0]['lemma']}".casefold()
        return replace(obs.fact, action=f"{verb} {scope}")
    return obs.fact


def _project(text, tokens, events):
    observations = extract(text, tokens, enhanced=True) if events else []
    accepted = []
    for index, event in enumerate(events):
        matches = [
            fact
            for ob in observations
            if (fact := _align(text, tokens, ob, event)) is not None
        ]
        if len(matches) == 1:
            accepted.append((index, matches[0]))
    return accepted


def _match(targets, names, facts):
    scores = []
    for target, other_names in zip(targets, names, strict=True):
        owner, item, action = target.identity
        scores.append(
            [
                1.0
                if (
                    f.identity[0] in (owner, *other_names)
                    and f.identity[1:] == (item, action)
                )
                else None
                for f in facts
            ]
        )
    return compare(targets, facts, scores)


def evaluate(by_text, syntax):
    """Project text-keyed five-slot events and score only after global assignment."""
    scored, traces = [], []
    raw_count = accepted_count = 0
    for group in contrasts():
        targets = [
            Fact(**{k: p[k] for k in Fact.__annotations__}) for p in group["points"]
        ]
        names = [
            aliases(
                p["owner"],
                tuple(group["passage"][i - 1] for i in p["lines"]),
                syntax,
                rivals=tuple(t.owner for t in targets if t.owner != p["owner"]),
            )
            for p in group["points"]
        ]
        for answer in group["answers"]:
            text = answer["text"]
            events = by_text.get(text, ())
            accepted = _project(text, syntax[text], events)
            verdicts = _match(targets, names, [f for _, f in accepted])
            raw_count += len(events)
            accepted_count += len(accepted)
            scored.append(
                (answer["kind"], answer["states"], [v.state for v in verdicts])
            )
            traces.append(
                dict(
                    group=group["id"],
                    kind=answer["kind"],
                    raw_events=len(events),
                    event_indices=[i for i, _ in accepted],
                    outcomes=[asdict(v) for v in verdicts],
                )
            )
    return {
        **_matrix(scored),
        "raw_events": raw_count,
        "accepted_events": accepted_count,
        "rejected_events": raw_count - accepted_count,
    }, traces
