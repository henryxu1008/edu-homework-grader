"""Capture VerbNet subcategorization alternatives, preserving inherited frames.

One-time, offline conversion. No example sentences or evaluation labels.
"""

from collections import defaultdict
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import sys

from relation_frames import CORPUS


def capture(corpus):
    if sha256(corpus.read_bytes()).hexdigest() != CORPUS:
        raise ValueError("VerbNet distribution changed")
    from nltk.corpus.reader.verbnet import VerbnetCorpusReader
    from nltk.data import ZipFilePathPointer

    vn = VerbnetCorpusReader(
        ZipFilePathPointer(str(corpus.resolve()), "verbnet3/"), r".*\.xml"
    )
    roles = defaultdict(set)

    def visit(node, inherited):
        frames = set(inherited)
        for f in vn.frames(node):
            # Only frames composed entirely of core nominal roles. Do not
            # collapse a syntactic PP, particle or secondary clause to an NP.
            signature = tuple(
                arg["modifiers"]["value"] if arg["pos_tag"] == "NP" else arg["pos_tag"]
                for arg in f["syntax"]
            )
            if (
                len(signature) not in (2, 3, 4)
                or signature[1] != "VERB"
                or any(
                    arg["pos_tag"] != ("VERB" if i == 1 else "NP")
                    for i, arg in enumerate(f["syntax"])
                )
            ):
                continue
            frames.add((node.attrib["ID"], *signature[:1], *signature[2:]))
        for lemma in vn.lemmas(node):
            if frames:
                roles[lemma.casefold()].update(frames)
        for subclass in node.findall("SUBCLASSES/VNSUBCLASS"):
            visit(subclass, frames)

    for name in sorted(vn.fileids()):
        visit(vn.xml(name), set())
    return dict(
        corpus=CORPUS,
        reader=version("nltk"),
        schema="nominal-verbnet-v1",
        verbs={k: sorted(v) for k, v in roles.items()},
    )


if __name__ == "__main__":
    src, out = map(Path, sys.argv[1:])
    data = capture(src)
    with out.open("xb") as f:
        f.write(
            (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode()
        )
