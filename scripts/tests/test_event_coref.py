"""Model-free regression tests for projecting local ONNX clusters to text."""

from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def tool(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import capture_event_coref

    return capture_event_coref


class _Span(list):
    def __init__(self, tokens):
        super().__init__(tokens)
        self.start = self[0].i
        self.end = self[-1].i + 1
        self.start_char = self[0].idx
        self.end_char = self[-1].idx + len(self[-1].text)
        self.root = self[-1]


class _Doc(list):
    def __init__(self, spec):
        super().__init__()
        offset = 0
        for item in spec.split():
            word, pos = item.split("/")
            self.append(SimpleNamespace(i=len(self), text=word, pos_=pos, idx=offset))
            offset += len(word) + 1
        self.text = " ".join(t.text for t in self)

    def __getitem__(self, key):
        result = super().__getitem__(key)
        return _Span(result) if isinstance(key, slice) and result else result


def test_preserve_span_coordinates_and_project_head(tool):
    doc = _Doc("The/DET café/NOUN opened/VERB ./PUNCT It/PRON closed/VERB")
    row = tool._resolve(doc, [[(0, 1), (4, 4)]])
    assert row["links"] == [["It", "café"]]
    assert [doc.text[a:b] for a, b in row["clusters"][0]] == ["The café", "It"]
    assert doc.text[slice(*row["candidates"][0]["antecedents"][0])] == "café"


@pytest.mark.parametrize(
    "spec,cluster,reason",
    [
        ("Ava/PROPN met/VERB Lia/PROPN She/PRON", [(0, 0), (3, 3)], "competing_names"),
        ("She/PRON saw/VERB Ava/PROPN", [(0, 0), (2, 2)], "no_prior_head"),
        (
            "Ava/PROPN ran/VERB She/PRON sat/VERB She/PRON",
            [(0, 0), (2, 2)],
            "repeated_surface",
        ),
        (
            "boy/NOUN met/VERB man/NOUN He/PRON",
            [(0, 0), (2, 2), (3, 3)],
            "multiple_heads",
        ),
    ],
)
def test_abstain_on_unresolved_references(tool, spec, cluster, reason):
    row = tool._resolve(_Doc(spec), [cluster])
    assert not row["links"]
    assert row["rejected"][0][1] == reason


@pytest.mark.parametrize("span", [(-1, -1), (1, 0), (0, 2)])
def test_do_not_silently_clip_model_spans(tool, span):
    with pytest.raises(ValueError, match="Invalid model mention"):
        tool._resolve(_Doc("Ava/PROPN She/PRON"), [[(0, 0), span]])


def test_truncation_is_explicit(tool):
    resolver = SimpleNamespace(
        max_spans=2,
        max_span_width=2,
        tokenizer=SimpleNamespace(
            encode=lambda *args, **kwargs: SimpleNamespace(ids=[0, 1, 2])
        ),
    )
    row = tool._infer(_Doc("June/PROPN jumped/VERB"), resolver)
    assert row["status"] == "too_long"
    assert not row["links"]


@pytest.mark.parametrize("raw", ["[]", '["test","test"]', '[" "]', '[{"text":"word"}]'])
def test_reject_bad_inputs_before_model_load(tool, tmp_path, raw):
    source = tmp_path / "input.json"
    target = tmp_path / "out.json"
    source.write_text(raw)
    with pytest.raises(ValueError, match="unique"):
        tool.capture(source, target, tmp_path)
    assert not target.exists()
    target.write_text("preserve")
    with pytest.raises(FileExistsError):
        tool.capture(source, target, tmp_path)
    assert target.read_text() == "preserve"


def test_reject_wrong_weights_without_inference(tool, tmp_path):
    (tmp_path / "config.json").write_text("{}")
    with pytest.raises(ValueError, match="Unexpected model artifact"):
        tool._verify(tmp_path)
