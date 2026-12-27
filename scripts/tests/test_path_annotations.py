"""Synthetic annotation files are held in memory. CI needs no private data."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import pytest


@pytest.fixture
def sample(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import path_annotations as reader

    doc = dict(
        id="demo",
        question="Which parcel?",
        lines=["📦 Iris packs tea.", "Tea costs €5."],
    )
    path = dict(
        id="demo",
        slot=0,
        steps=[[1, "Iris", "tea"], [2, "Tea", "€5"]],
        joins=["repeat"],
        support=[],
    )
    alpha = [path, dict(deepcopy(path), slot=1)]
    beta = deepcopy(alpha)
    beta[0]["joins"] = ["alias"]
    beta[0]["steps"][1][2] = "5"
    gold = [
        dict(deepcopy(row), predicates=[[7, 12], [4, 9]], ellipsis=[]) for row in alpha
    ]
    gold[1]["ellipsis"] = [2]
    data = {
        "blind.json": [doc],
        "alpha.json": alpha,
        "beta.json": beta[::-1],
        "gold-r2.json": gold,
    }

    class MemoryPath(Path):
        def read_bytes(self):
            return json.dumps(data[self.name], ensure_ascii=False).encode()

    def pin():
        pins = {
            name: sha256(MemoryPath(name).read_bytes()).hexdigest() for name in data
        }
        monkeypatch.setattr(reader, "PINS", pins)

    pin()
    monkeypatch.setattr(reader, "_EXPECTED", (1, 2, 4, 2, 1))
    return data, pin, lambda: reader.load_annotations(MemoryPath("."))


def test_unicode_coordinates_and_independent_counts(sample):
    _, _, load = sample
    docs, paths, stats = load()
    doc = docs["demo"]
    assert doc["text"] == " ".join(doc["lines"])
    first, second = paths["demo", 1]["steps"]
    assert first["ellipsis"] is False and second["ellipsis"] is True
    assert second["line"] == 2
    assert doc["text"][slice(*first["predicate"])] == "packs"
    assert doc["text"][slice(*second["source"])] == "Tea"
    assert doc["text"][slice(*second["target"])] == "€5"
    assert doc["text"][slice(*second["predicate"])] == "costs"
    assert stats["documents"] == dict(agree=0, total=1)
    assert stats["paths"] == dict(agree=1, total=2)
    assert stats["steps"] == dict(agree=3, total=4)
    assert stats["boundaries"] == dict(agree=7, total=8)
    assert stats["joins"] == dict(agree=1, total=2)
    assert stats["support"] == dict(agree=2, total=2)
    assert stats["adjudicated"]["paths"]["alpha_only"] == 1
    assert stats["adjudicated"]["ellipsis"] == 1
    assert "demo" not in json.dumps(stats)


@pytest.mark.parametrize(
    "name", ["blind.json", "alpha.json", "beta.json", "gold-r2.json"]
)
def test_any_changed_file_invalidates_receipt(sample, name):
    data, _, load = sample
    data[name].clear()
    with pytest.raises(ValueError, match="digest mismatch"):
        load()


@pytest.mark.parametrize(
    "change",
    [
        {"slot": 1},
        {"joins": []},
        {"support": [3]},
        {"steps": [[1, "Iris", "Tea"], [2, "Tea", "€5"]]},
        {"steps": [[1, "Iris", "a"], [2, "Tea", "€5"]]},
        {"predicates": [[7, 12], [4, 14]]},
        {"predicates": [[7, 12]]},
        {"ellipsis": [0]},
        {"ellipsis": [3]},
    ],
)
def test_even_pinned_invalid_annotations_fail(sample, change):
    data, pin, load = sample
    data["gold-r2.json"][0].update(change)
    pin()
    with pytest.raises(ValueError):
        load()
