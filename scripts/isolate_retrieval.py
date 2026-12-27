"""Isolate the three non-enhanced frame sets without replacing the frozen v1 run."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import zipfile

from diagnose_operands import checked
from diagnose_paths import _predict, _scripts
from diagnose_relations import BASE
from path_annotations import load_annotations
from path_audit import evaluate
from path_captures import load_captures
from path_inputs import load_inputs

ORIGINAL = "6e66da4848f05ebb7cb50bd66f4b1ff5d782045f0700865f98c7fa6637711497"


def isolate(syntax):
    """Strip enhanced arcs before frame generation AND predicate scope checks."""
    return {
        text: [dict(t, extra=[]) for t in tokens] for text, tokens in syntax.items()
    }


def run(archive, events, relations, pilot, inputs):
    original = json.loads(
        checked(
            BASE.parent / "docs/examples/reading-entity-paths-v1.json",
            ORIGINAL,
            text=True,
        )
    )
    if _scripts() != original["metadata"]["scripts"]:
        raise ValueError("Frozen retrieval code changed")
    with zipfile.ZipFile(BytesIO(checked(inputs, original["archive"]["sha256"]))) as z:
        folder = zipfile.Path(z)
        docs, gold, _ = load_annotations(folder)
        syntax, owners, _ = load_inputs(archive, events, relations, pilot, docs)
        texts = {k: d["text"] for k, d in docs.items()}
        prompts, outputs, clusters, _ = load_captures(folder, texts, syntax)
    results, frames, *_ = _predict(
        docs, owners, isolate(syntax), prompts, outputs, clusters
    )
    counts = {
        mode: evaluate(results[mode], frames[mode], gold)[0]
        for mode in ("syntax", "srl", "srl_coref")
    }
    return dict(
        version="reading-retrieval-isolation-v1",
        original_receipt=ORIGINAL,
        source_sha256=sha256(
            Path(__file__).read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest(),
        development_only=True,
        without_enhanced_arcs=counts,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("archive", "events", "relations", "pilot", "inputs", "output"):
        parser.add_argument(field, type=Path)
    args = vars(parser.parse_args())
    output = args.pop("output")
    report = run(**args)
    with output.open("x", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(report, sort_keys=True, indent=2) + "\n")
