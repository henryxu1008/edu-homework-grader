"""First-pass inference accepts exactly three texts per case. Gold is separate."""

from hashlib import sha256
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from capture_multifact_syntax import load
from diagnose_operands import checked
from diagnose_relations import _json
from relation_paths import Document
from scope_bind import trace
from scope_pins import FRESH, SYNTAX

FIELDS = ("question", "source", "answer")


def inputs(raw, trees):
    if sha256(raw).hexdigest() != FRESH:
        raise ValueError("Synthetic inputs changed")
    rows = json.loads(raw)
    if any(set(row) != set(FIELDS) for row in rows):
        raise ValueError("Unexpected input field")
    texts = sorted({r[f] for r in rows for f in FIELDS})
    syntax = load(SimpleNamespace(read_bytes=lambda: trees), texts, SYNTAX)
    return [tuple(Document(row[f], syntax[row[f]], {}) for f in FIELDS) for row in rows]


def predict(raw, trees):
    return [trace(*case) for case in inputs(raw, trees)]


if __name__ == "__main__":
    folder, output = map(Path, sys.argv[1:])
    predictions = predict(
        checked(folder / "inputs.json", FRESH), checked(folder / "syntax.json", SYNTAX)
    )
    content = _json(predictions)
    with output.open("xb") as f:
        f.write(content)
    print(len(predictions), sha256(content).hexdigest())
