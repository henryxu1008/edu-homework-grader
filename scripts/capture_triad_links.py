"""Offline GLiNER2 relation candidates, never independent evidence of ownership.

Use a network-disabled CPU process. The sole input is a JSON object mapping
document IDs (first ten SHA-256 digits) to plain source texts. No prompts,
questions, answers, proposed pairs or annotations are passed to the model.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from hashlib import file_digest, sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import zipfile

import capture_event_gliner as gliner

RELATIONS = {
    "same_as": "Two different mentions name the same entity.",
    "refers_to": "A pronoun or substitute expression refers to an earlier mention.",
    "part_of": "A component or member is part of a larger whole or group.",
    "located_in": "An entity is located in a place or container.",
    "belongs_to": "An object or resource belongs to an owner.",
    "sent_to": "An object is transferred to a recipient or destination.",
    "has_quantity": "An entity has an explicitly stated quantity or measurement.",
}
PACKAGES = {
    "gliner2": gliner.LIBRARY,
    "safetensors": "0.8.0",
    "tokenizers": "0.23.3",
    "torch": "2.13.0+cpu",
    "transformers": "5.27.1",
}
CAPTURE_SHA256 = "987e9982c739b2e9ca9c63ec374cd9aa2e4d75688b06d6d993f50d1024c30b28"


@dataclass(frozen=True)
class Link:
    """Directed Unicode half-open spans and the lower endpoint confidence."""

    label: str
    head: tuple[int, int]
    tail: tuple[int, int]
    confidence: float


def _encode(obj):
    return (
        json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n"
    ).encode()


def metadata(texts):
    if (
        not isinstance(texts, dict)
        or not texts
        or any(
            not isinstance(text, str)
            or not text.strip()
            or key != sha256(text.encode()).hexdigest()[:10]
            for key, text in texts.items()
        )
    ):
        raise ValueError("Expected plain source texts keyed by document digest")
    return dict(
        version="reading-triad-links-v1",
        model=gliner.MODEL,
        revision=gliner.REVISION,
        weight_sha256=gliner.WEIGHT,
        assets_sha256=gliner.ASSETS,
        packages=PACKAGES.copy(),
        input_sha256=sha256(_encode(texts)).hexdigest(),
        relations=RELATIONS.copy(),
        order=list(RELATIONS),
        threshold=gliner.THRESHOLD,
        batch_size=gliner.BATCH,
        seed=0,
        device="cpu",
    )


def _endpoint(text, span):
    if not gliner._surface(text, span) or set(span) != {
        "text",
        "start",
        "end",
        "confidence",
    }:
        raise ValueError("Invalid GLiNER2 endpoint")
    score = span["confidence"]
    if type(score) not in (int, float) or not gliner.THRESHOLD <= score <= 1:
        raise ValueError("Invalid GLiNER2 confidence")
    return (span["start"], span["end"]), score


def _links(text, row):
    # GLiNER2 2.2.2 returns empty schema slots under their bare names and
    # predictions under the full description-qualified names. Only accept
    # the exact declared descriptions, never a prefix or an invented label.
    names = {f"{k}: {v}": k for k, v in RELATIONS.items()}
    if (
        not isinstance(row, dict)
        or not RELATIONS.keys() <= row.keys() <= RELATIONS.keys() | names.keys()
    ):
        raise ValueError("Mismatched relation types")
    for name in sorted(row):
        label = names.get(name, name)
        if not isinstance(row[name], list) or (name != label and row[label]):
            raise ValueError("Invalid relations")
        for pair in row[name]:
            if not isinstance(pair, dict) or pair.keys() != {"head", "tail"}:
                raise ValueError("Invalid relation pair")
            head, a = _endpoint(text, pair["head"])
            tail, b = _endpoint(text, pair["tail"])
            yield Link(label, head, tail, min(a, b))


def load_links(
    path: Path | zipfile.Path, texts: dict[str, str]
) -> dict[str, tuple[Link, ...]]:
    """Replay an exact private capture without importing any model package."""
    data = path.read_bytes()
    if sha256(data).hexdigest() != CAPTURE_SHA256:
        raise ValueError("Relation capture digest mismatch")
    saved = json.loads(data)
    rows = saved.pop("rows", None) if isinstance(saved, dict) else None
    if (
        not isinstance(rows, dict)
        or _encode(saved) != _encode(metadata(texts))
        or rows.keys() != texts.keys()
    ):
        raise ValueError("Mismatched relation metadata or documents")
    return {key: tuple(_links(texts[key], rows[key])) for key in sorted(texts)}


def _verify_snapshot(snapshot):
    assets = sha256()
    for name in (
        "added_tokens.json",
        "config.json",
        "encoder_config/config.json",
        "special_tokens_map.json",
        "spm.model",
        "tokenizer.json",
        "tokenizer_config.json",
    ):
        assets.update(
            name.encode() + b"\0" + sha256((snapshot / name).read_bytes()).digest()
        )
    with (snapshot / "model.safetensors").open("rb") as stream:
        if (
            assets.hexdigest() != gliner.ASSETS
            or file_digest(stream, "sha256").hexdigest() != gliner.WEIGHT
        ):
            raise ValueError("Unexpected GLiNER2 assets or weights")
    if {name: version(name) for name in PACKAGES} != PACKAGES:
        raise ValueError("Unexpected GLiNER2 packages")


def capture(source: Path, snapshot: Path, output: Path):
    if output.exists():
        raise FileExistsError(output)
    raw = source.read_bytes()
    texts = json.loads(raw)
    trace = metadata(texts)
    if raw != _encode(texts):
        raise ValueError("Expected canonical sorted source input")
    _verify_snapshot(snapshot)
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    import torch
    from gliner2 import GLiNER2

    torch.set_num_threads(3)
    torch.manual_seed(trace["seed"])
    model = GLiNER2.from_pretrained(str(snapshot.resolve()), map_location="cpu")
    model.eval()
    with torch.inference_mode():
        results = model.batch_extract_relations(
            list(texts.values()),
            RELATIONS,
            batch_size=gliner.BATCH,
            threshold=gliner.THRESHOLD,
            include_spans=True,
            include_confidence=True,
        )
    trace["rows"] = {
        k: row["relation_extraction"] for k, row in zip(texts, results, strict=True)
    }
    payload = _encode(trace)
    with output.open("xb") as stream:
        stream.write(payload)
    print(len(texts), "documents", sha256(payload).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    capture(args.source, args.snapshot, args.output)
