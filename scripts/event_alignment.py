"""Offline role alignment audit. Even an aligned mention is not a grading decision."""

from __future__ import annotations

from collections import Counter

from diagnose_multifacts import _targets
from event_evidence import locate, validate
from event_roles import corroborate

from edu_grader.reading import _words
from edu_grader.reading_assignment import assign
from edu_grader.reading_multifact_review import _names, _role, propose
from edu_grader.reading_quantities import inspect_quantities


def _lemma(tokens, span):
    return next(
        (t["lemma"].casefold() for t in tokens if (t["start"], t["end"]) == span), ""
    )


def _identity(text, tokens, event, names, rivals, role, links):
    """No amounts or reference values participate in the identity matrix."""
    if not role or not names:
        return None
    actor, action, _, _, other = event.roles
    requested, verb = role
    actor = links.get(actor, actor)
    participant = actor if requested == "subject" else other
    if not participant or not action:
        return None
    if not corroborate(text, tokens, event.roles):
        return None
    if _words(participant).removeprefix("the ") not in names - rivals:
        return None
    if requested != "subject":
        # Never equate a comparator, recipient and denominator solely
        # because the model put all three in its fifth column.
        actual = _role(text, tokens, participant)
        if not actual or actual[0] != requested:
            return None
    if verb and _lemma(tokens, event.spans[1]) != verb:
        return None
    return 1.0


def audit(question, text, targets, syntax, prediction, links):
    """Compare only after assignment. Stay downstream of cached semantic checks."""
    events, _ = validate(prediction)
    tokens = syntax[text]
    names = [
        _names(t, question, tuple(x.owner for x in targets if x is not t), syntax)
        for t in targets
    ]
    matrix = []
    for i, target in enumerate(targets):
        rivals = set().union(*(s for j, s in enumerate(names) if j != i))
        role = _role(question, syntax[question], target.owner)
        matrix.append(
            [_identity(text, tokens, e, names[i], rivals, role, links) for e in events]
        )
    # Reuse the original citation path and eligibility constraints without
    # importing any expected points or extending the original grade.
    _, original = propose(question, text, targets, syntax, enhanced=True)
    result = []
    for target, pair, prior in zip(targets, assign(matrix), original, strict=True):
        row = dict(
            pair=pair.state,
            event=pair.index,
            candidates=len(events),
            previous=prior.verdict.state,
            path=prior.path,
            eligible=target.eligible,
        )
        if pair.index is not None:
            event = events[pair.index]
            actor, _, amount, item, _ = event.roles
            quote = locate(text, target.answer_quote or "")
            quoted = event.inside(quote)
            if actor in links:
                span = locate(text, links[actor])
                quoted = bool(
                    quoted and span and quote[0] <= span[0] < span[1] <= quote[1]
                )
            # Compare the whole source quote. Never rebuild it from a bare
            # numerator, which could lose a denominator or comparison.
            comparison = inspect_quantities(target.reference, target.answer_quote or "")
            row.update(
                quoted=quoted,
                complete=bool(actor and amount and item),
                quantity=comparison.result,
            )
        result.append(row)
    return result


def development(cases, rows, syntax, resolutions):
    totals = Counter()
    traces = []
    for source, b in cases:
        text = source["answer"]
        decisions = audit(
            source["question"],
            text,
            _targets(source),
            syntax,
            rows[text],
            dict(resolutions[text]),
        )
        totals["answers"] += 1
        totals["swapped_answers"] += int(b["kind"] == "swapped")
        traces.append(dict(index=b["index"], decisions=decisions))
        for i, d in enumerate(decisions):
            if str(i) in b["blocked"]:
                totals["original_points"] += 1
                if d["previous"] == "supported":
                    totals["prior_recovered"] += 1
                    continue
                prefix = "residual_"
            elif b["kind"] == "swapped":
                prefix = "swapped_"
            else:
                continue
            totals[prefix + "points"] += 1
            totals[prefix + "candidate_present"] += int(d["candidates"] != 0)
            totals[prefix + d["pair"]] += 1
            if d["pair"] != "matched":
                continue
            if not d["quoted"] or not d["complete"]:
                continue
            totals[prefix + "quoted"] += 1
            totals[prefix + d["quantity"]] += 1
            if d["eligible"] and d["path"] and d["quantity"] == "equivalent":
                totals[prefix + "corroborated"] += 1
    for p in ("residual_", "swapped_"):
        for name in (
            "points",
            "matched",
            "quoted",
            "equivalent",
            "conflict",
            "corroborated",
        ):
            totals[p + name] += 0
    return dict(totals), traces
