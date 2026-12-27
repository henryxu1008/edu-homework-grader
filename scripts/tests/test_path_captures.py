"""Synthetic capture replay. No model packages, weights or private texts required."""

from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import zipfile

import pytest


@pytest.fixture
def example(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import path_captures as reader

    pins = {}
    monkeypatch.setattr(reader, "PINS", pins)
    materials = {"b": "Ada ran", "a": "Zoë saw her"}
    syntax = {}
    for text in materials.values():
        syntax[text] = [
            dict(
                start=text.index(word),
                end=text.index(word) + len(word),
                pos="VERB" if i == 1 else "NOUN",
                sent=0,
            )
            for i, word in enumerate(text.split())
        ]

    def save(name, data):
        raw = json.dumps(data, ensure_ascii=False).encode()
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        pins[name] = sha256(raw).hexdigest()
        return pins[name]

    texts = [materials["a"], materials["b"]]
    srl = reader.srl
    coref = reader.coref
    save(
        "srl/capture.json",
        dict(
            version="propbank-paths-v1",
            model=srl.MODEL,
            revision=srl.REVISION,
            files=srl.FILES,
            packages=reader._SRL_PACKAGES,
            input_sha256=save("srl/prompts.json", srl.prompts(materials, syntax)),
            outputs=["", "ARG-0: Ada"],
        ),
    )
    save(
        "coref/out/snapshot.json",
        dict(
            schema_version="reading-event-coref-v1",
            engine="spacy-coref",
            version=coref.PACKAGES["spacy-coref"],
            model=coref.MODEL,
            revision=coref.REVISION,
            packages=coref.PACKAGES,
            input_sha256=save("coref/texts.json", texts),
            files_sha256=coref.FILES,
            weight_sha256=coref.FILES["model.onnx"],
            rows=[
                dict(status="ok", text=texts[0], clusters=[[[0, 3], [8, 11]]]),
                dict(status="ok", text=texts[1], clusters=[]),
            ],
            diagnostic="PRIVATE",
        ),
    )
    return reader, materials, syntax, save


def test_folder_and_zip_keep_empty_positions_and_private_text_out_of_receipt(
    example, tmp_path
):
    reader, materials, syntax, _ = example
    loaded = reader.load_captures(tmp_path, materials, syntax)
    req, out, groups, meta = loaded
    assert [r["id"] for r in req] == ["a", "b"]
    assert out == ["", "ARG-0: Ada"]
    assert groups == {"Zoë saw her": [[[0, 3], [8, 11]]], "Ada ran": []}
    assert meta["srl"]["empty_outputs"] == 1
    assert meta["coref"]["statuses"] == {"ok": 2}
    assert meta["coref"]["mentions"] == 2
    receipt = json.dumps(meta, ensure_ascii=False)
    assert not any(word in receipt for word in ("Zoë", "Ada", "PRIVATE"))
    archive = BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        for name in reader.PINS:
            z.writestr("inputs/" + name, (tmp_path / name).read_bytes())
    with zipfile.ZipFile(archive) as z:
        assert (
            reader.load_captures(zipfile.Path(z, "inputs/"), materials, syntax)
            == loaded
        )


def test_digest_checked_before_replay(example, tmp_path):
    reader, materials, syntax, _ = example
    for name in reader.PINS:
        file = tmp_path / name
        raw = file.read_bytes()
        file.write_bytes(raw + b" ")
        with pytest.raises(ValueError, match="digest"):
            reader.load_captures(tmp_path, materials, syntax)
        file.write_bytes(raw)


@pytest.mark.parametrize("name", ["srl/prompts.json", "coref/texts.json"])
def test_inputs_must_be_regenerated_even_with_new_pins(example, tmp_path, name):
    reader, materials, syntax, save = example
    inputs = json.loads((tmp_path / name).read_bytes())
    capture = (
        "srl/capture.json" if name.startswith("srl") else "coref/out/snapshot.json"
    )
    data = json.loads((tmp_path / capture).read_bytes())
    data["input_sha256"] = save(name, inputs[::-1])
    save(capture, data)
    with pytest.raises(ValueError, match="inputs"):
        reader.load_captures(tmp_path, materials, syntax)


@pytest.mark.parametrize("name", ["srl/capture.json", "coref/out/snapshot.json"])
@pytest.mark.parametrize("field", ["revision", "input_sha256", "model", "packages"])
def test_mismatched_capture_identity(example, tmp_path, name, field):
    reader, materials, syntax, save = example
    data = json.loads((tmp_path / name).read_bytes())
    save(name, data | {field: "changed"})
    with pytest.raises(ValueError, match="metadata"):
        reader.load_captures(tmp_path, materials, syntax)


@pytest.mark.parametrize("outputs", [["one"], [None, "two"]])
def test_incomplete_decodes(example, tmp_path, outputs):
    reader, materials, syntax, save = example
    name = "srl/capture.json"
    save(name, json.loads((tmp_path / name).read_bytes()) | dict(outputs=outputs))
    with pytest.raises(ValueError, match="outputs"):
        reader.load_captures(tmp_path, materials, syntax)


@pytest.mark.parametrize(
    "change",
    [
        dict(status="unaligned"),
        dict(text="Ada ran"),
        dict(clusters=[[[0, 3], [8, 12]]]),
        dict(clusters=[[[1, 3], [8, 11]]]),
        dict(clusters=[[[0, 3], [0, 3]]]),
        dict(clusters=[[[False, 3], [8, 11]]]),
    ],
)
def test_cluster_rows_require_status_identity_and_literal_boundaries(
    example, tmp_path, change
):
    reader, materials, syntax, save = example
    name = "coref/out/snapshot.json"
    data = json.loads((tmp_path / name).read_bytes())
    data["rows"][0].update(change)
    save(name, data)
    with pytest.raises(ValueError, match="coreference"):
        reader.load_captures(tmp_path, materials, syntax)
