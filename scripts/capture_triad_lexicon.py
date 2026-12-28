"""Project direct WordNet relations onto a source vocabulary, offline."""

from collections import defaultdict
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import sys

from diagnose_operands import checked

WORDNET = "cbda5ea6eef7f36a97a43d4a75f85e07fccbb4f23657d27b4ccbc93e2646ab59"


def capture(corpus: Path, path: Path, output: Path):
    import nltk
    from nltk.corpus import wordnet as wn

    checked(corpus / "corpora/wordnet.zip", WORDNET)
    nltk.data.path[:] = [str(corpus)]
    source = path.read_bytes()
    terms = {
        t["lemma"].casefold()
        for tokens in json.loads(source)["documents"].values()
        for t in tokens
        if t["pos"] in {"NOUN", "ADJ", "ADV"}
    }
    edges = defaultdict(set)
    for w in sorted(terms):
        for syn in wn.synsets(w, pos=wn.ADJ):
            for other in [syn, *syn.similar_tos()]:
                for name in other.lemma_names():
                    other_word = name.casefold()
                    if other_word in terms and other_word != w:
                        edges[tuple(sorted((w, other_word)))].add(syn.name())
    # Restrict action equivalence to a shared most frequent verb sense.
    # Never pick a sense based on the answer's quantity or gold outcome.
    verbs = {}
    for word in sorted(wn.all_lemma_names(pos=wn.VERB)):
        senses = wn.synsets(word, pos=wn.VERB)
        if senses and "_" not in word:
            verbs[word] = senses[0].name()
    data = dict(
        version="triad-wordnet-v2",
        verbs=verbs,
        wordnet=wn.get_version(),
        nltk=version("nltk"),
        vocabulary_sha256=sha256(source).hexdigest(),
        corpus_sha256=WORDNET,
        pairs=[[a, b, sorted(v)] for (a, b), v in sorted(edges.items())],
    )
    with output.open("xb") as f:
        f.write(json.dumps(data, sort_keys=True).encode())


if __name__ == "__main__":
    capture(*map(Path, sys.argv[1:]))
