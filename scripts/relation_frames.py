"""Build an offline projection of VerbNet 3.3 roles. NLTK is build-only."""

from __future__ import annotations

import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path

CORPUS = "fa0136a7699c52f0bd532dc5adc0914745aa4369a52ae1465cb11841060ec1de"
VERSION = "reading-verbnet-roles-v1"
WORDNET = "cbda5ea6eef7f36a97a43d4a75f85e07fccbb4f23657d27b4ccbc93e2646ab59"


def _licenses(frame):
    """Match semantic predicates AND argument order, never example sentences."""
    roles = tuple(
        a["modifiers"]["value"] if a["pos_tag"] == "NP" else a["pos_tag"]
        for a in frame["syntax"]
    )
    predicates = {s["predicate_value"] for s in frame["semantics"] if not s["negated"]}
    if {"motion", "cause"} <= predicates and roles[:3] == ("Agent", "VERB", "Theme"):
        if len(roles) == 3:
            yield "agent_theme"
        if roles[3:] == ("PREP", "Destination"):
            yield "agent_theme_goal"
    if {"motion", "path_rel"} <= predicates:
        if roles in (("Theme", "VERB", "Goal"), ("Theme", "VERB", "Destination")):
            yield "theme_direct_goal"
        if roles == ("Theme", "VERB", "PREP", "Destination"):
            yield "theme_goal"
    if roles == ("Theme", "VERB", "Value") and "value" in predicates:
        yield "measurement"
    if roles == ("Pivot", "VERB", "Theme") and "contain" in predicates:
        yield "contents"
    if roles == ("Theme", "VERB", "PREP", "Location") and "location" in predicates:
        yield "theme_location"


def enrich(roles, wordnet):
    """Restrict a location frame to motion using the first verbal sense and PP frame.

    A WordNet cue is recorded separately so the stricter run can be replayed
    using exactly the same syntax and VerbNet data.
    """
    if sha256(wordnet.read_bytes()).hexdigest() != WORDNET:
        raise ValueError("Expected the NLTK WordNet 3.0 distribution")
    from nltk.corpus.reader.wordnet import WordNetCorpusReader
    from nltk.data import ZipFilePathPointer

    wn = WordNetCorpusReader(
        ZipFilePathPointer(str(wordnet.resolve()), "wordnet/"), None
    )
    for lemma, entries in roles.items():
        loc = entries.pop("theme_location", None)
        if not loc or "theme_goal" in entries:
            continue
        senses = wn.synsets(lemma, "v")
        if (
            senses
            and senses[0].lexname() == "verb.motion"
            and 4 in senses[0].frame_ids()
        ):
            entries["directed_location"] = [*loc, senses[0].name()]
    return {k: v for k, v in roles.items() if v}


def build(path: Path):
    if sha256(path.read_bytes()).hexdigest() != CORPUS:
        raise ValueError("Expected the NLTK verbnet3 3.3 distribution")
    from nltk.corpus.reader.verbnet import VerbnetCorpusReader
    from nltk.data import ZipFilePathPointer

    vn = VerbnetCorpusReader(
        ZipFilePathPointer(str(path.resolve()), "verbnet3/"), r".*\.xml"
    )
    by_verb = defaultdict(lambda: defaultdict(set))

    def visit(node, inherited):
        name = node.attrib["ID"]
        frames = inherited | {
            (role, name) for f in vn.frames(node) for role in _licenses(f)
        }
        for lemma in vn.lemmas(node):
            for role, cls in frames:
                by_verb[lemma][role].add(cls)
        for child in node.findall("SUBCLASSES/VNSUBCLASS"):
            visit(child, frames)

    for file in sorted(vn.fileids()):
        visit(vn.xml(file), set())
    return {
        verb: {k: sorted(v) for k, v in roles.items()}
        for verb, roles in by_verb.items()
    }


def encode(roles, syntax=None):
    if syntax is not None:
        lemmas = {
            t["lemma"] for doc in syntax.values() for t in doc if t["pos"] == "VERB"
        }
        roles = {k: v for k, v in roles.items() if k in lemmas}
    return (
        json.dumps(
            dict(version=VERSION, corpus=CORPUS, wordnet=WORDNET, roles=roles),
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("wordnet", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--syntax", type=Path, help="Limit the test snapshot to public syntax"
    )
    args = parser.parse_args()
    subset = json.loads(args.syntax.read_bytes())["documents"] if args.syntax else None
    raw = encode(enrich(build(args.corpus), args.wordnet), subset)
    with args.output.open("xb") as out:
        out.write(raw)
    print(sha256(raw).hexdigest())
