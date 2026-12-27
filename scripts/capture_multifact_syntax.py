"""Offline syntax capture. The caller stores a trusted digest outside this sensitive file.

Capture in a dedicated process: pyBART temporarily changes module-level functions.
Replay uses only the standard library and never re-parses missing documents.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

SCHEMA = "reading-multifact-syntax-v1"
MODELS = ("en_core_web_sm", "en_core_web_trf")
_LABEL = re.compile(r"[a-zA-Z][a-zA-Z0-9_:-]{0,63}")
_KEYS = {"start", "end", "lemma", "pos", "dep", "head", "sent", "extra"}


def _texts(texts):
    if (
        not isinstance(texts, list)
        or not texts
        or any(not isinstance(t, str) or not t.strip() for t in texts)
    ):
        raise ValueError("Missing syntax input")
    return {hashlib.sha256(t.encode()).hexdigest(): t for t in texts}


def _extra(relations, sent, index, token):
    # pyBART uses 1-based local IDs, a dummy root and fractional IDs for
    # copies. Reject uncertain or alternative provenance anywhere in the
    # chain before stripping annotations from the dependency label.
    extra = set()
    for parent, relation in relations:
        pid = parent.get_conllu_field("id")
        if type(pid) is not int or not 1 <= pid <= len(sent) or pid == index + 1:
            continue
        if "UNC" in relation or "#" in relation:
            continue
        dep = relation.partition("@")[0]
        head = sent.start + pid - 1
        if dep.lower() == "root" or not _LABEL.fullmatch(dep):
            continue
        if (dep.lower(), head) != (token["dep"].lower(), token["head"]):
            extra.add((dep, head))
    return [list(edge) for edge in sorted(extra)]


def _enhance(sentences, tokens):
    from pybart.api import Converter
    from pybart.converter import ConvsCanceler, convert
    from pybart.spacy_wrapper import parse_spacy_sent

    # Read the converted graph directly. Rebuilding a spaCy Doc would replace
    # the original coordinate system and can introduce synthetic words.
    cancel = ConvsCanceler()
    config = Converter(
        remove_unc=True,
        remove_node_adding_conversions=True,
        funcs_to_cancel=cancel,
    ).config
    try:
        graphs, _ = convert([parse_spacy_sent(s) for s in sentences], *config)
    finally:
        cancel.restore_funcs()
    for sent, graph in zip(sentences, graphs, strict=True):
        for index in range(len(sent)):
            token = tokens[sent.start + index]
            token["extra"] = _extra(
                graph[index + 1].get_new_relations(), sent, index, token
            )


def _tokens(doc, enhanced):
    sentences = list(doc.sents)
    tokens = [
        dict(
            start=t.idx,
            end=t.idx + len(t.text),
            lemma=t.lemma_,
            pos=t.pos_,
            dep=t.dep_,
            head=t.head.i,
            sent=n,
            extra=[],
        )
        for n, sent in enumerate(sentences)
        for t in sent
    ]
    if enhanced:
        _enhance(sentences, tokens)
    return tokens


def capture(
    texts: list[str],
    target: Path,
    *,
    model: str = "en_core_web_sm",
    enhanced: bool = False,
) -> None:
    """Parse each distinct text once using already-installed local packages."""
    if model not in MODELS or type(enhanced) is not bool:
        raise ValueError("Unexpected syntax configuration")
    if target.exists():
        raise FileExistsError(target)
    inputs = _texts(texts)
    from importlib.metadata import version

    import spacy

    parser = spacy.load(model, exclude=["ner"])
    docs = {}
    for (key, text), doc in zip(
        inputs.items(), parser.pipe(inputs.values()), strict=True
    ):
        if doc.text != text:
            raise ValueError("Parser changed input")
        docs[key] = _tokens(doc, enhanced)
        _validate(text, docs[key], enhanced)
    result = dict(
        schema_version=SCHEMA,
        model=model,
        model_version=parser.meta["version"],
        spacy_version=spacy.__version__,
        pybart_version=version("pybart-nlp") if enhanced else None,
        documents=docs,
    )
    raw = json.dumps(result, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    with target.open("xb") as out:
        out.write((raw + "\n").encode())


def _validate(text, tokens, enhanced):
    if not isinstance(tokens, list) or not 0 < len(tokens) <= len(text):
        raise ValueError("Malformed syntax tokens")
    end = 0
    sentence = -1
    for i, t in enumerate(tokens):
        if (
            not isinstance(t, dict)
            or t.keys() != _KEYS
            or any(type(t[k]) is not int for k in ("start", "end", "sent", "head"))
            or not end <= t["start"] < t["end"] <= len(text)
            or text[end : t["start"]].strip()
            or not 0 <= t["head"] < len(tokens)
            or not 0 <= t["sent"] <= sentence + 1
            or t["sent"] < sentence
            or not isinstance(t["lemma"], str)
            or not t["lemma"]
            or not isinstance(t["dep"], str)
            or not _LABEL.fullmatch(t["dep"])
            or not isinstance(t["pos"], str)
            or not re.fullmatch(r"[A-Z]{1,12}", t["pos"])
            or not isinstance(t["extra"], list)
            or (t["extra"] and not enhanced)
            or (t["head"] == i) != (t["dep"] == "ROOT")
        ):
            raise ValueError("Malformed syntax token")
        end, sentence = t["end"], t["sent"]
    if text[end:].strip():
        raise ValueError("Incomplete syntax coverage")

    roots = set()
    for i, t in enumerate(tokens):
        head = t["head"]
        if tokens[head]["sent"] != t["sent"]:
            raise ValueError("Cross-sentence dependency")
        if head == i:
            if t["sent"] in roots:
                raise ValueError("Multiple dependency roots")
            roots.add(t["sent"])
        seen = {(t["dep"].lower(), head)}
        for edge in t["extra"]:
            if (
                not isinstance(edge, list)
                or len(edge) != 2
                or not isinstance(edge[0], str)
                or not _LABEL.fullmatch(edge[0])
                or edge[0].lower() == "root"
                or "UNC" in edge[0]
                or type(edge[1]) is not int
                or not 0 <= edge[1] < len(tokens)
                or edge[1] == i
                or tokens[edge[1]]["sent"] != t["sent"]
                or (edge[0].lower(), edge[1]) in seen
            ):
                raise ValueError("Malformed enhanced edge")
            seen.add((edge[0].lower(), edge[1]))

    # A basic dependency tree must reach its unique sentence root. Extra
    # graph edges can legitimately be cyclic and are not part of the tree.
    done = {i for i, t in enumerate(tokens) if t["head"] == i}
    for i in range(len(tokens)):
        path = set()
        while i not in done:
            if i in path:
                raise ValueError("Dependency cycle")
            path.add(i)
            i = tokens[i]["head"]
        done.update(path)


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate syntax field")
    return obj


def load(target: Path, texts: list[str], digest: str) -> dict[str, list[dict]]:
    """Return original text -> tokens, with zero-based document-global head indices."""
    raw = target.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("Syntax digest mismatch")
    data = json.loads(raw, object_pairs_hook=_unique)
    inputs = _texts(texts)
    fields = {
        "schema_version",
        "model",
        "model_version",
        "spacy_version",
        "pybart_version",
        "documents",
    }
    if (
        not isinstance(data, dict)
        or data.keys() != fields
        or data["schema_version"] != SCHEMA
        or data["model"] not in MODELS
        or not isinstance(data["documents"], dict)
        or data["documents"].keys() != inputs.keys()
    ):
        raise ValueError("Unexpected syntax metadata or inputs")
    enhanced = data["pybart_version"] is not None
    versions = [data["model_version"], data["spacy_version"]]
    if enhanced:
        versions.append(data["pybart_version"])
    if not all(
        isinstance(v, str) and re.fullmatch(r"\d+\.\d+\.\d+", v) for v in versions
    ):
        raise ValueError("Missing dependency version")
    for key, text in inputs.items():
        _validate(text, data["documents"][key], enhanced)
    return {text: data["documents"][key] for key, text in inputs.items()}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("texts", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--model", choices=MODELS, required=True)
    parser.add_argument("--enhanced", action="store_true")
    args = parser.parse_args()
    capture(
        json.loads(args.texts.read_bytes()),
        args.output,
        model=args.model,
        enhanced=args.enhanced,
    )
    print(hashlib.sha256(args.output.read_bytes()).hexdigest())
