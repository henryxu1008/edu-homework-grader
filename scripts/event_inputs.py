"""Freeze a text-only development bundle for local event extraction."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path

import multifact_inputs

FIXTURE = Path(__file__).parent / "tests/fixtures/reading_events_v1.json"
FIXTURE_SHA256 = "f738dbb97d95c7a78ef23084f43f0460766a0f147ce80cf413ef91e623ac9754"
INPUT_SHA256 = "68eec38142756d34b12c755ccd4f6c50a5e348210f3e8eebe5edc0e72f85ec19"


def freeze() -> list[dict]:
    """Verify the original annotations before any comparison or projection."""
    raw = FIXTURE.read_bytes().replace(b"\r\n", b"\n")
    if sha256(raw).hexdigest() != FIXTURE_SHA256:
        raise ValueError("Event fixture differs from the pinned v1 annotations")
    rows = json.loads(raw)
    if len(rows) != 30 or len({r["id"] for r in rows}) != len(rows):
        raise ValueError("Unexpected event fixture identities")
    for row in rows:
        text = row["text"]
        for event in row["events"]:
            if (
                len(event) != 5
                or not all(event[:4])
                or any(text.count(part) != 1 for part in event if part)
            ):
                raise ValueError("Missing or ambiguous event span")
        for mention, antecedent in row["links"]:
            if (
                text.count(mention) != 1
                or text.count(antecedent) != 1
                or text.index(antecedent) >= text.index(mention)
                or not any(e[0] == mention for e in row["events"])
            ):
                raise ValueError("Unbound or reversed event link")
    return rows


def encode(texts: list[str]) -> bytes:
    """Bind both the exact inputs and their order to the development version."""
    raw = json.dumps(texts, ensure_ascii=False).encode()
    if sha256(raw).hexdigest() != INPUT_SHA256:
        raise ValueError("Event input bundle differs from the pinned v1 texts")
    return raw


def collect(archive: Path, baseline: Path) -> tuple[list[str], list[tuple[dict, dict]]]:
    """Keep labeled cases in memory for diagnosis. Only texts go to extractors."""
    cases = [
        (row, b)
        for row, b in multifact_inputs.records(archive, baseline)
        if b["blocked"] or b["kind"] == "swapped"
    ]
    unique = {r["text"] for r in freeze()}
    unique.update(a["text"] for g in multifact_inputs.contrasts() for a in g["answers"])
    unique.update(row["answer"] for row, _ in cases)
    texts = sorted(unique, key=lambda text: sha256(text.encode()).digest())
    encode(texts)
    return texts, cases


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "baseline", "destination"):
        cli.add_argument(name, type=Path)
    args = cli.parse_args()
    texts, _ = collect(args.archive, args.baseline)
    raw = encode(texts)
    with args.destination.open("xb") as stream:
        stream.write(raw)
    print(len(texts), "unique texts", sha256(raw).hexdigest())


if __name__ == "__main__":
    main()
