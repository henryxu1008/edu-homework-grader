"""Freeze a WordNet projection on unlabelled syntax. Only the capture needs NLTK."""

from importlib.metadata import version
import json
from pathlib import Path
import sys
from capture_triad_lexicon import WORDNET
from diagnose_operands import checked


def capture(corpus, terms, out):
    import nltk
    from nltk.corpus import wordnet as wn

    checked(corpus / "corpora/wordnet.zip", WORDNET)
    nltk.data.path[:] = [str(corpus)]
    domains = {}
    for pos, word in sorted(
        set(
            (t["pos"], t["lemma"].casefold())
            for tokens in terms.values()
            for t in tokens
            if t["pos"] in ("VERB", "NOUN", "PROPN")
        )
    ):
        kind = "v" if pos == "VERB" else "n"
        senses = wn.synsets(word, kind)
        if senses:
            domains[kind + "." + word] = dict(
                first=senses[0].name(), domain=senses[0].lexname(), senses=len(senses)
            )
    data = dict(
        version="kernel-wordnet-v1",
        nltk=version("nltk"),
        wordnet=wn.get_version(),
        sha256=WORDNET,
        domains=domains,
    )
    with out.open("xb") as stream:
        stream.write(
            (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode()
        )


if __name__ == "__main__":
    corpus, syntax, path = map(Path, sys.argv[1:])
    capture(corpus, json.loads(syntax.read_bytes()), path)
