"""Offline identity alignment. A number can verify a match but cannot select one."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .reading_assignment import assign
from .reading_quantities import inspect_quantities


@dataclass(frozen=True, slots=True)
class Fact:
    owner: str
    item: str
    action: str
    amount: str

    @property
    def identity(self):
        return tuple(s.casefold().strip() for s in (self.owner, self.item, self.action))


@dataclass(frozen=True, slots=True)
class Verdict:
    state: Literal["supported", "insufficient", "conflict"]
    reason: str
    observation: int | None = None


def compare(targets: list[Fact], observations: list[Fact], scores=None) -> tuple[Verdict, ...]:
    """Mutually exclusive matching with separate uncertainty and contradiction states.

    Without surface evidence use only fully annotated role tuples (oracle control).
    Unknown observations are never a claim of contradiction.
    """
    if scores is None:
        scores = [
            [1.0 if all(t.identity) and t.identity == f.identity else None for f in observations]
            for t in targets
        ]
    if len(scores) != len(targets) or any(len(row) != len(observations) for row in scores):
        raise ValueError("Identity matrix does not match the evidence")
    verdicts = []
    for target, pair in zip(targets, assign(scores), strict=True):
        i = pair.index
        if i is None:
            verdicts.append(Verdict("insufficient", pair.state))
            continue
        proof = inspect_quantities(target.amount, observations[i].amount)
        if proof.result == "equivalent":
            verdicts.append(Verdict("supported", proof.reason, i))
        elif proof.result == "conflict":
            verdicts.append(Verdict("conflict", proof.reason, i))
        else:
            verdicts.append(Verdict("insufficient", proof.reason, i))
    return tuple(verdicts)
