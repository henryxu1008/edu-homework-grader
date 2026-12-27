"""Verify frozen SRL and coreference evidence without loading either model."""

from hashlib import sha256
import json
from pathlib import Path
import zipfile

import capture_event_coref as coref
import capture_path_srl as srl

PINS = {
    "srl/prompts.json": "996ba24a351fd5f33908295dbbcccd34b1133cc332ec31b892a147a28fe90af6",
    "srl/capture.json": "fc2853ecdc3314dd0b50a5206eea33e43752719c7c872ef5e758b66fffaa17f5",
    "coref/texts.json": "9b41322d19361bf4598160ed1044e99e7cc6f48d9a43fea0d95b8d8cc1eb751a",
    "coref/out/snapshot.json": "4137dcde8df6f554c70c5fb25a36d9b4005c692c6a4888279aa2a6639a210dee",
}
_SRL_PACKAGES = {
    "safetensors": "0.8.0",
    "tokenizers": "0.23.3",
    "torch": "2.13.0+cpu",
    "transformers": "5.27.1",
}


def _read(folder, name):
    raw = (folder / name).read_bytes()
    if sha256(raw).hexdigest() != PINS[name]:
        raise ValueError("Capture digest mismatch for " + name)
    return json.loads(raw)


def _records(folder, name, expected, key):
    data = _read(folder, name)
    if (
        not isinstance(data, dict)
        or any(data.get(k) != v for k, v in expected.items())
        or not isinstance(data.get(key), list)
    ):
        raise ValueError("Unexpected capture metadata or records for " + name)
    return data[key]


def _clusters(texts, rows, syntax):
    result = {}
    for text, row in zip(texts, rows, strict=True):
        if (
            not isinstance(row, dict)
            or row.get("text") != text
            or row.get("status") != "ok"
            or not isinstance(row.get("clusters"), list)
        ):
            raise ValueError("Mismatched or incomplete coreference row")
        starts = {t["start"] for t in syntax[text]}
        ends = {t["end"] for t in syntax[text]}
        for group in row["clusters"]:
            if not isinstance(group, list) or len(group) < 2:
                raise ValueError("Incomplete coreference cluster")
            for span in group:
                if (
                    not isinstance(span, list)
                    or len(span) != 2
                    or not all(type(i) is int for i in span)
                    or not 0 <= span[0] < span[1] <= len(text)
                    or span[0] not in starts
                    or span[1] not in ends
                ):
                    raise ValueError("Unaligned coreference mention")
            if len(set(map(tuple, group))) != len(group):
                raise ValueError("Duplicate coreference mention")
        result[text] = row["clusters"]
    return result


def load_captures(
    folder: Path | zipfile.Path, materials: dict[str, str], syntax: dict
) -> tuple[list[dict], list[str], dict[str, list], dict]:
    """Return private requests, outputs and clusters, then public provenance/counts."""
    texts = [materials[key] for key in sorted(materials)]
    if (
        not texts
        or len(set(texts)) != len(texts)
        or set(texts) != syntax.keys()
        or _read(folder, "coref/texts.json") != texts
    ):
        raise ValueError("Mismatched coreference inputs")
    requests = srl.prompts(materials, syntax)
    saved = _read(folder, "srl/prompts.json")
    # Compare JSON types too: a boolean is not an integer line number.
    if json.dumps(saved, sort_keys=True) != json.dumps(requests, sort_keys=True):
        raise ValueError("Mismatched SRL inputs")

    srl_meta = dict(
        version="propbank-paths-v1",
        model=srl.MODEL,
        revision=srl.REVISION,
        files=srl.FILES,
        packages=_SRL_PACKAGES,
        input_sha256=PINS["srl/prompts.json"],
    )
    outputs = _records(folder, "srl/capture.json", srl_meta, "outputs")
    # Empty decodes are abstentions. Keep their slots for positional replay.
    if len(outputs) != len(requests) or not all(isinstance(o, str) for o in outputs):
        raise ValueError("Mismatched SRL outputs")
    coref_meta = dict(
        schema_version="reading-event-coref-v1",
        engine="spacy-coref",
        version=coref.PACKAGES["spacy-coref"],
        model=coref.MODEL,
        revision=coref.REVISION,
        packages=coref.PACKAGES,
        input_sha256=PINS["coref/texts.json"],
        files_sha256=coref.FILES,
        weight_sha256=coref.FILES["model.onnx"],
    )
    rows = _records(folder, "coref/out/snapshot.json", coref_meta, "rows")
    clusters = _clusters(texts, rows, syntax)
    srl_meta.update(
        requests=len(requests), empty_outputs=sum(not o.strip() for o in outputs)
    )
    coref_meta.update(
        documents=len(rows),
        statuses={"ok": len(rows)},
        clusters=sum(map(len, clusters.values())),
        mentions=sum(len(group) for groups in clusters.values() for group in groups),
    )
    return requests, outputs, clusters, dict(srl=srl_meta, coref=coref_meta)
