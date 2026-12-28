"""Synthetic basic and enhanced dependency trees. No parser or labels."""

from pathlib import Path

import pytest


@pytest.fixture
def question(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for name in ("scripts", "services/grader/src", "packages/processor-policy/src"):
        monkeypatch.syspath_prepend(str(root / name))
    import triad_question

    return triad_question


def _read(question, tree, *, enhanced=True):
    text, tokens = "", []
    for row in tree.strip().splitlines():
        word, pos, dep, index = row.split()
        head = int(index)
        extra = [["conj:and", head]] if enhanced and dep == "conj" else []
        start = len(text)
        text += word + " "
        tokens.append(
            dict(
                start=start,
                end=len(text) - 1,
                lemma=word.casefold(),
                pos=pos,
                dep=dep,
                head=head,
                sent=0,
                extra=extra,
            )
        )
    doc = question.Document(text.rstrip(), tokens, {})
    spans = question.focus(doc)
    return tuple(map(doc.literal, spans)) if spans else None


_NAMES = """
Did AUX aux 4
Áine PROPN nsubj 4
and CCONJ cc 1
Bo PROPN conj 1
run VERB ROOT 4
? PUNCT punct 4
"""


def test_literal_spans_need_both_conjunction_observations(question):
    assert _read(question, _NAMES) == ("Áine", "Bo")
    assert _read(question, _NAMES, enhanced=False) is None
    assert _read(question, _NAMES.replace("and", "or")) is None
    assert _read(question, _NAMES.replace("Bo", "áine")) is None
    assert _read(question, "") is None


def test_shared_nominal_head_not_invented(question):
    assert _read(
        question,
        """
        Compare VERB ROOT 0
        blue ADJ amod 4
        and CCONJ cc 1
        yellow ADJ conj 1
        vans NOUN dobj 0
    """,
    ) == ("blue", "yellow")


def test_repeated_head_contrasts_in_qualifier(question):
    tree = """
        Compare VERB ROOT 0
        results NOUN dobj 0
        from ADP prep 1
        South PROPN compound 4
        Park PROPN pobj 2
        and CCONJ cc 1
        results NOUN conj 1
        from ADP prep 6
        East PROPN compound 9
        Park PROPN pobj 7
    """
    assert _read(question, tree) == ("South Park", "East Park")
    assert _read(question, tree.replace("from ADP prep 6", "at ADP prep 6")) is None


def test_parallel_predicates_reject_competing_objects(question):
    tree = """
        Mo PROPN nsubj 1
        collects VERB ROOT 1
        stamps NOUN dobj 1
        and CCONJ cc 1
        Jo PROPN nsubj 5
        buys VERB conj 1
        stamps NOUN dobj 5
    """
    assert _read(question, tree) == ("Mo", "Jo")
    assert (
        _read(question, tree.replace("stamps NOUN dobj 5", "coins NOUN dobj 5")) is None
    )


def test_coordinated_prepositions_and_relative_clauses(question):
    tree = """
        Look VERB ROOT 0
        in ADP prep 0
        boxes NOUN pobj 1
        Lu PROPN nsubj 4
        made VERB relcl 2
        and CCONJ cc 1
        in ADP conj 1
        boxes NOUN pobj 6
        Kim PROPN nsubj 9
        made VERB relcl 7
    """
    assert _read(question, tree) == ("Lu", "Kim")
    assert (
        _read(question, tree.replace("made VERB relcl 7", "sold VERB relcl 7")) is None
    )


def test_gapped_clause_needs_parallel_modifiers(question):
    tree = """
        How SCONJ advmod 1
        many ADJ amod 2
        vans NOUN nsubj 3
        came VERB ROOT 3
        and CCONJ cc 3
        how SCONJ advmod 6
        many ADJ amod 7
        buses NOUN conj 3
    """
    assert _read(question, tree) == ("vans", "buses")
    assert _read(question, tree.replace("many ADJ amod 7", "few ADJ amod 7")) is None
