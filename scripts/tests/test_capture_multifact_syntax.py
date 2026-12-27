"""Offline syntax contract tests with no downloaded parser or model."""

import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest


@pytest.fixture
def syntax(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import capture_multifact_syntax

    return capture_multifact_syntax


TEXT = "Zoë ran. Ana sang."


def _tree():
    return [
        dict(
            start=start,
            end=end,
            lemma=word,
            pos=pos,
            dep=dep,
            head=head,
            sent=sent,
            extra=[],
        )
        for start, end, word, pos, dep, head, sent in (
            (0, 3, "Zoë", "PROPN", "nsubj", 1, 0),
            (4, 7, "run", "VERB", "ROOT", 1, 0),
            (7, 8, ".", "PUNCT", "punct", 1, 0),
            (9, 12, "Ana", "PROPN", "nsubj", 4, 1),
            (13, 17, "sing", "VERB", "ROOT", 4, 1),
            (17, 18, ".", "PUNCT", "punct", 4, 1),
        )
    ]


def _write(path, tokens, **overrides):
    data = dict(
        schema_version="reading-multifact-syntax-v1",
        model="en_core_web_sm",
        spacy_version="3.8.21",
        model_version="3.8.0",
        pybart_version="2.2.6",
        documents={hashlib.sha256(TEXT.encode()).hexdigest(): tokens},
    )
    data.update(overrides)
    raw = json.dumps(data).encode()
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def test_capture_once_and_load_without_model(syntax, tmp_path, monkeypatch):
    calls = []
    target = tmp_path / "evidence.json"

    def pipe(values):
        calls.append(list(values))
        yield SimpleNamespace(text=TEXT)

    parser = SimpleNamespace(meta={"version": "3.8.0"}, pipe=pipe)
    spacy = SimpleNamespace(__version__="3.8.21", load=lambda *a, **kw: parser)
    monkeypatch.setitem(sys.modules, "spacy", spacy)
    monkeypatch.setattr(syntax, "_tokens", lambda doc, enhanced: _tree())
    syntax.capture([TEXT, TEXT], target)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    with pytest.raises(FileExistsError):
        syntax.capture([TEXT], target)
    assert calls == [[TEXT]]
    monkeypatch.setitem(sys.modules, "spacy", None)
    assert syntax.load(target, [TEXT], digest) == {TEXT: _tree()}
    with pytest.raises(ValueError, match="inputs"):
        syntax.load(target, [TEXT, "Another sentence."], digest)
    with pytest.raises(ValueError, match="digest"):
        syntax.load(target, [TEXT], "0" * 64)
    with pytest.raises(ValueError, match="configuration"):
        syntax.capture([TEXT], target, model="./custom")


def test_reject_duplicate_fields_even_with_matching_digest(syntax, tmp_path):
    path = tmp_path / "raw.json"
    raw = b'{"model":1,"model":2}'
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="Duplicate"):
        syntax.load(path, [TEXT], hashlib.sha256(raw).hexdigest())


@pytest.mark.parametrize(
    "change",
    [
        dict(start=True),
        dict(end=2),
        dict(end=6),
        dict(head=4),
        dict(sent=2),
        dict(head=0, dep="ROOT"),
        dict(head=-1),
        dict(head=1.0),
        dict(extra=[["nsubj", 1]]),
        dict(extra=[["nsubj", 4]]),
        dict(extra=[["dobj", 1.5]]),
        dict(extra=[["dobj@conj(UNC)", 1]]),
        dict(extra=[["dobj", 1], ["dobj", 1]]),
        dict(extra=[["dobj", False]]),
    ],
)
def test_reject_invalid_tokens_or_edges(syntax, tmp_path, change):
    path = tmp_path / "raw.json"
    tokens = _tree()
    tokens[0].update(change)
    with pytest.raises(ValueError):
        syntax.load(path, [TEXT], _write(path, tokens))


def test_basic_cycle_and_unregistered_extra_edges(syntax, tmp_path):
    path = tmp_path / "raw.json"
    tokens = _tree()
    tokens[0]["head"] = 2
    tokens[2]["head"] = 0
    with pytest.raises(ValueError, match="cycle"):
        syntax.load(path, [TEXT], _write(path, tokens))
    tokens = _tree()
    tokens[0]["extra"] = [["dobj", 1]]
    with pytest.raises(ValueError):
        syntax.load(path, [TEXT], _write(path, tokens, pybart_version=None))
    assert syntax.load(path, [TEXT], _write(path, tokens))[TEXT] == tokens


def test_extra_edges_use_absolute_real_nodes_and_reject_uncertainty(syntax):
    def node(i):
        return SimpleNamespace(get_conllu_field=lambda field: i)

    edges = [
        (node(0), "nsubj"),
        (node(2.1), "nsubj"),
        (node(2), "dobj"),
        (node(5), "dobj@amod()+conj(UNC)"),
        (node(6), "dobj@acl()#1"),
        (node(4), "nsubj"),
        (node(5), "nsubj@conj()"),
        (node(5), "nsubj"),
    ]
    assert syntax._extra(edges, range(10, 16), 1, {"dep": "nsubj", "head": 13}) == [
        ["nsubj", 14]
    ]
