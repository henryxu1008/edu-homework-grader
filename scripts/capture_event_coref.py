"""Offline, CPU-only pronoun links from pinned spaCy and spacy-coref weights.

Input contains only unique raw texts. Clusters use half-open character offsets
in the original text. Ambiguous links are retained as candidates for audit.
"""

import argparse
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
from time import perf_counter

MODEL = "talmago/allennlp-coref-onnx-mMiniLMv2-L12-H384-distilled-from-XLMR-Large"
REVISION = "5d20fd4ab84224b0659c4ee37943d9caf460751d"
FILES = {
    "config.json": "a64d7b320e615439bea1c468cb8d794a9a496ed5a858d85acb7e7f8f4dec5c2f",
    "tokenizer.json": "2a0d7366dd7780ea36cc42431dd74cd79289b783ab01acd33013fcc96865a8e9",
    "model.onnx": "be2ad55e2b36c7e4e007aadc01d151e3d1f563c8f62a349736a17cb5ea27abe4",
}
PACKAGES = {
    "spacy-coref": "0.1.1",
    "spacy": "3.8.21",
    "en-core-web-sm": "3.8.0",
    "onnxruntime": "1.22.1",
    "tokenizers": "0.21.4",
    "huggingface-hub": "0.34.4",
}


def _verify(directory):
    for name, digest in FILES.items():
        with (directory / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError("Unexpected model artifact: " + name)
    for package, pin in PACKAGES.items():
        if version(package) != pin:
            raise ValueError("Unexpected version: " + package)


def _bounds(token):
    return [token.idx, token.idx + len(token.text)]


def _resolve(doc, clusters):
    """Preserve raw evidence. Emit a link only for a unique earlier noun head."""
    evidence, candidates, links, rejected = [], {}, [], []
    for group in clusters:
        spans = []
        for start, end in group:
            if not 0 <= start <= end < len(doc):
                raise ValueError("Invalid model mention")
            spans.append(doc[start : end + 1])
        evidence.append([[s.start_char, s.end_char] for s in spans])
        for mention in spans:
            if len(mention) != 1 or mention.root.pos_ != "PRON":
                continue
            prior = candidates.setdefault(mention.start, set())
            for antecedent in spans:
                if antecedent.end <= mention.start and antecedent.root.pos_ in {
                    "PROPN",
                    "NOUN",
                }:
                    prior.add(antecedent.root.i)
    raw = []
    for i, choices in sorted(candidates.items()):
        mention = doc[i]
        raw.append(
            {
                "mention": _bounds(mention),
                "antecedents": [_bounds(doc[j]) for j in sorted(choices)],
            }
        )
        if len(choices) != 1:
            rejected.append([i, "multiple_heads" if choices else "no_prior_head"])
            continue
        head = doc[next(iter(choices))]
        # A model may pick just one of several names despite genuine ambiguity.
        # Keep its original decision in candidates and withhold that projection.
        if head.pos_ == "PROPN" and any(
            other.pos_ == "PROPN" and other.text.casefold() != head.text.casefold()
            for other in doc[:i]
        ):
            rejected.append([i, "competing_names"])
            continue
        if any(sum(t.text == word.text for t in doc) != 1 for word in (mention, head)):
            rejected.append([i, "repeated_surface"])
            continue
        links.append([mention.text, head.text])
    return dict(clusters=evidence, candidates=raw, rejected=rejected, links=links)


def _infer(doc, resolver):
    row = dict(
        text=doc.text, events=[], links=[], clusters=[], candidates=[], rejected=[]
    )
    words = [token.text for token in doc]
    # The upstream library truncates candidate spans silently. Preserve explicit
    # abstentions instead of resolving only a prefix of the document.
    count = sum(min(i, resolver.max_span_width) for i in range(1, len(doc) + 1))
    encoding = resolver.tokenizer.encode(words, is_pretokenized=True)
    if count > resolver.max_spans or len(encoding.ids) > 512:
        return row | {"status": "too_long"}
    if {i for i in encoding.word_ids if i is not None} != set(range(len(doc))):
        return row | {"status": "unaligned"}
    (clusters,) = resolver([words])["clusters"]
    return row | _resolve(doc, clusters) | {"status": "ok"}


def capture(source, output, directory):
    if output.exists():
        raise FileExistsError(output)
    raw = source.read_bytes()
    texts = json.loads(raw)
    if (
        not isinstance(texts, list)
        or not texts
        or not all(type(t) is str and t.strip() for t in texts)
        or len(set(texts)) != len(texts)
    ):
        raise ValueError("Expected a list of unique nonempty texts")
    _verify(directory)
    os.environ["HF_HUB_OFFLINE"] = "1"
    import spacy
    from spacy_coref import CoreferenceResolver

    spacy.require_cpu()
    nlp = spacy.load("en_core_web_sm", exclude=["ner"])
    resolver = CoreferenceResolver.from_pretrained(str(directory.resolve(strict=True)))
    if resolver.session.get_providers() != ["CPUExecutionProvider"]:
        raise ValueError("Expected CPU-only provider")
    start = perf_counter()
    rows = [_infer(nlp(text), resolver) for text in texts]
    result = dict(
        schema_version="reading-event-coref-v1",
        engine="spacy-coref",
        version=PACKAGES["spacy-coref"],
        model=MODEL,
        revision=REVISION,
        input_sha256=hashlib.sha256(raw).hexdigest(),
        weight_sha256=FILES["model.onnx"],
        files_sha256=FILES,
        packages=PACKAGES,
        python=platform.python_version(),
        seconds=round(perf_counter() - start, 6),
        rows=rows,
    )
    with output.open("xb") as stream:
        stream.write(
            (json.dumps(result, ensure_ascii=False, sort_keys=True) + "\n").encode()
        )
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument(
        "--model-dir", type=Path, default=Path("artifacts/ai-evaluation/coref11/model")
    )
    args = cli.parse_args()
    result = capture(args.source, args.output, args.model_dir)
    print(len(result["rows"]), "documents in", result["seconds"], "seconds")
