"""Offline GLiNER2 event capture from unlabeled raw text only.

The model directory must contain the pinned Hugging Face snapshot. Run this
script in a separate CPU process with the network disabled. All model outputs,
including incomplete records, remain in the private trace.
"""

from __future__ import annotations

import argparse
from hashlib import file_digest, sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
from time import perf_counter

MODEL = "fastino/gliner2-base-v1"
REVISION = "f9634218e53580c56edf0de97ca1a7d3f1c2354e"
WEIGHT = "845fc4bd93c525b86124c58ab4f56c9eacf8587953086b14c501fab25957c007"
LIBRARY = "2.2.2"
ASSETS = "3a15989f4166db85a30c2986c68df17ba1c0f035c17f656b7f9de786de907257"
LABEL = "quantity event"
FIELDS = {
    "actor": "Agent or owner in this asserted event, retaining the pronoun as written",
    "action": "Main verb of this asserted event",
    "amount": "Number, fraction or ratio including adjacent direction of change, without units",
    "item": "Head noun of counted object or measurement unit",
    "other": "Recipient, comparison target or denominator in this event, if explicit",
}
BATCH = 8
THRESHOLD = 0.5


def _surface(text, span):
    if span is None:
        return ""
    if not isinstance(span, dict):
        raise ValueError("Missing GLiNER2 offsets")
    start, end = span.get("start"), span.get("end")
    if (
        type(start) is not int
        or type(end) is not int
        or not 0 <= start < end <= len(text)
        or text[start:end] != span.get("text")
    ):
        raise ValueError("Invalid GLiNER2 source span")
    return text[start:end]


def records(texts, outputs):
    rows = []
    for text, raw in zip(texts, outputs, strict=True):
        events = []
        for event in raw[LABEL]:
            if event.keys() != FIELDS.keys():
                raise ValueError("Unexpected GLiNER2 event schema")
            fields = [_surface(text, event[name]) for name in FIELDS]
            if fields[2]:
                events.append(fields)
        rows.append(dict(text=text, events=events, links=[], raw=raw))
    return rows


def capture(source: Path, output: Path, model_dir: Path):
    if output.exists():
        raise FileExistsError(output)
    data = source.read_bytes()
    texts = json.loads(data)
    if (
        not isinstance(texts, list)
        or not texts
        or any(not isinstance(t, str) or not t.strip() for t in texts)
        or len(texts) != len(set(texts))
    ):
        raise ValueError("Expected unique unlabelled texts")

    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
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
            name.encode() + b"\0" + sha256((model_dir / name).read_bytes()).digest()
        )
    if assets.hexdigest() != ASSETS:
        raise ValueError("Unexpected GLiNER2 tokenizer or configuration")
    weights = model_dir / "model.safetensors"
    with weights.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != WEIGHT:
            raise ValueError("Unexpected GLiNER2 checkpoint")
    if version("gliner2") != LIBRARY:
        raise ValueError("Unexpected GLiNER2 version")

    import torch
    from gliner2 import GLiNER2

    torch.manual_seed(0)
    start = perf_counter()
    extractor = GLiNER2.from_pretrained(str(model_dir.resolve()), map_location="cpu")
    extractor.eval()
    schema = extractor.create_schema()
    record = schema.structure(LABEL)
    for name, description in FIELDS.items():
        record.field(name, dtype="str", description=description)
    ready = perf_counter()
    with torch.inference_mode():
        outputs = extractor.batch_extract(
            texts,
            schema,
            batch_size=BATCH,
            threshold=THRESHOLD,
            include_spans=True,
            include_confidence=True,
        )
    elapsed = perf_counter() - ready
    rows = records(texts, outputs)
    trace = dict(
        schema_version="reading-events-gliner-v1",
        engine="gliner2",
        version=LIBRARY,
        model=MODEL,
        revision=REVISION,
        weight_sha256=WEIGHT,
        assets_sha256=ASSETS,
        input_sha256=sha256(data).hexdigest(),
        runtime=dict(
            python=platform.python_version(),
            torch=torch.__version__,
            transformers=version("transformers"),
            device="cpu",
        ),
        options=dict(
            label=LABEL,
            fields=FIELDS,
            field_order=list(FIELDS),
            threshold=THRESHOLD,
            batch_size=BATCH,
            seed=0,
        ),
        timing_seconds=dict(load=round(ready - start, 3), inference=round(elapsed, 3)),
        rows=rows,
    )
    payload = json.dumps(trace, ensure_ascii=False, sort_keys=True, allow_nan=False)
    with output.open("xb") as stream:
        stream.write((payload + "\n").encode())
    print(len(rows), "documents", trace["timing_seconds"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument(
        "--model-dir", type=Path, default=Path("artifacts/ai-evaluation/gliner11/model")
    )
    args = cli.parse_args()
    capture(args.source, args.output, args.model_dir)
