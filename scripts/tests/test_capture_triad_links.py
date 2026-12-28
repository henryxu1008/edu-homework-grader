"""Relation capture and isolated replay with synthetic documents only."""

from contextlib import nullcontext
from hashlib import sha256
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import zipfile

import pytest


@pytest.fixture
def api(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import capture_triad_links

    return capture_triad_links


@pytest.fixture
def sample(api):
    first = "🌱 Jade packed a bag. The bag belongs to Jade."
    second = "Empty."
    texts = {sha256(t.encode()).hexdigest()[:10]: t for t in (first, second)}
    rows = {k: {label: [] for label in api.RELATIONS} for k in texts}
    key = next(iter(texts))
    rows[key]["belongs_to"].append(
        dict(
            head=dict(text="bag", start=25, end=28, confidence=0.83),
            tail=dict(text="Jade", start=40, end=44, confidence=0.97),
        )
    )
    return texts, key, dict(api.metadata(texts), rows=rows)


def _pin(api, trace, path, monkeypatch):
    data = api._encode(trace)
    path.write_bytes(data)
    monkeypatch.setattr(api, "CAPTURE_SHA256", sha256(data).hexdigest())


def test_zip_replay_keeps_exact_mentions_and_direction(
    api, sample, tmp_path, monkeypatch
):
    texts, key, trace = sample
    path = tmp_path / "links.json"
    _pin(api, trace, path, monkeypatch)
    expected = {k: () for k in texts}
    expected[key] = (api.Link("belongs_to", (25, 28), (40, 44), 0.83),)
    assert api.load_links(path, texts) == expected
    with zipfile.ZipFile(tmp_path / "bundle.zip", "w") as z:
        z.write(path, path.name)
    with zipfile.ZipFile(tmp_path / "bundle.zip") as z:
        assert api.load_links(zipfile.Path(z) / path.name, texts) == expected
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="digest"):
        api.load_links(path, texts)


def test_exact_description_keys_and_empty_schema_slots(api, sample):
    texts, key, trace = sample
    row = trace["rows"][key]
    name = "belongs_to: " + api.RELATIONS["belongs_to"]
    row[name], row["belongs_to"] = row["belongs_to"], []
    assert list(api._links(texts[key], row)) == [
        api.Link("belongs_to", (25, 28), (40, 44), 0.83)
    ]
    row["belongs_to"] = row[name]
    with pytest.raises(ValueError, match="Invalid relations"):
        list(api._links(texts[key], row))
    row["belongs_to"] = []
    row[name + "!"] = row.pop(name)
    with pytest.raises(ValueError, match="types"):
        list(api._links(texts[key], row))


@pytest.mark.parametrize(
    "change",
    [
        {"start": True},
        {"end": -1},
        {"text": "Jade"},
        {"confidence": True},
        {"confidence": 0.49},
        {"confidence": 1.01},
    ],
)
def test_reject_invalid_endpoint(api, sample, tmp_path, monkeypatch, change):
    texts, key, trace = sample
    trace["rows"][key]["belongs_to"][0]["head"].update(change)
    path = tmp_path / "links.json"
    _pin(api, trace, path, monkeypatch)
    with pytest.raises(ValueError):
        api.load_links(path, texts)


@pytest.mark.parametrize(
    "change", ["missing", "label", "tail", "order", "model", "source"]
)
def test_check_origins_even_with_fresh_hash(api, sample, tmp_path, monkeypatch, change):
    texts, key, trace = sample
    if change == "missing":
        del trace["rows"][key]
    elif change == "label":
        trace["rows"][key]["unknown"] = []
    elif change == "tail":
        del trace["rows"][key]["belongs_to"][0]["tail"]
    elif change == "order":
        trace["order"].reverse()
    elif change == "model":
        trace["revision"] = "latest"
    elif change == "source":
        texts[key] += "!"
    path = tmp_path / "links.json"
    _pin(api, trace, path, monkeypatch)
    with pytest.raises(ValueError):
        api.load_links(path, texts)


def test_model_receives_only_sorted_texts(api, sample, tmp_path, monkeypatch):
    texts, _, trace = sample
    path, output = tmp_path / "texts.json", tmp_path / "links.json"
    path.write_bytes(api._encode(texts))
    monkeypatch.setattr(api, "_verify_snapshot", lambda _: None)
    for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setitem(
        sys.modules,
        "torch",
        SimpleNamespace(
            set_num_threads=lambda n: None,
            manual_seed=lambda n: None,
            inference_mode=nullcontext,
        ),
    )

    def extract(raw, labels, **options):
        assert raw == [texts[k] for k in sorted(texts)]
        assert labels == api.RELATIONS
        assert options["include_spans"] and options["include_confidence"]
        return [dict(relation_extraction=trace["rows"][k]) for k in sorted(texts)]

    model = SimpleNamespace(eval=lambda: None, batch_extract_relations=extract)
    factory = SimpleNamespace(from_pretrained=lambda path, map_location: model)
    monkeypatch.setitem(sys.modules, "gliner2", SimpleNamespace(GLiNER2=factory))
    api.capture(path, tmp_path, output)
    assert json.loads(output.read_bytes()) == trace
    with pytest.raises(FileExistsError):
        api.capture(path, tmp_path, output)


def test_reject_non_text_before_model_load(api, tmp_path):
    path = tmp_path / "texts.json"
    path.write_bytes(api._encode({"id": {"lines": ["Text."], "question": "Who?"}}))
    with pytest.raises(ValueError, match="plain source"):
        api.capture(path, tmp_path, tmp_path / "output")
