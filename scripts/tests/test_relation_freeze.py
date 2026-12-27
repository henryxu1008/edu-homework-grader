"""Deterministic, write-once publication tests on synthetic files."""

from hashlib import sha256
import json
from pathlib import Path
import zipfile

import pytest


@pytest.fixture
def freeze(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from freeze_relations import freeze

    return freeze


def test_receipt_and_archive_independent_of_order_and_file_times(freeze, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_bytes(b"{}")
    b.write_bytes(b"[]\n")
    members = {"results/report.json": a, "inputs/roles.json": b}
    metadata = {"revision": "abc", "sources": {"v8": "abc", "v11": "xyz"}}
    one, two = tmp_path / "output/a.zip", tmp_path / "b.zip"
    receipt = freeze(one, members, metadata)
    b.touch()
    repeated = freeze(
        two,
        dict(reversed(members.items())),
        dict(sources={"v11": "xyz", "v8": "abc"}, revision="abc"),
    )
    assert one.read_bytes() == two.read_bytes() and receipt == repeated
    with zipfile.ZipFile(one) as archive:
        assert archive.namelist() == sorted([*members, "manifest.json"])
        assert all(i.date_time == (1980, 1, 1, 0, 0, 0) for i in archive.infolist())
        manifest = archive.read("manifest.json")
        assert json.loads(manifest) == {
            "schema_version": "reading-relations-archive-v1",
            "metadata": metadata,
            "files": {
                k: sha256(p.read_bytes()).hexdigest() for k, p in members.items()
            },
        }
    assert receipt == {
        "sha256": sha256(one.read_bytes()).hexdigest(),
        "manifest_sha256": sha256(manifest).hexdigest(),
        "bytes": one.stat().st_size,
    }


@pytest.mark.parametrize(
    "name",
    [
        "",
        ".",
        "..",
        "/x",
        r"..\x",
        "a/../x",
        "a//x",
        "a/./x",
        "C:/x",
        "a\0b",
        "MANIFEST.JSON",
        "x.zip",
    ],
)
def test_unsafe_names_fail_before_reading_sources(freeze, tmp_path, name):
    with pytest.raises(ValueError):
        freeze(tmp_path / "a.zip", {name: tmp_path / "missing"}, {})


@pytest.mark.parametrize(
    "names", [("P", "p"), ("p", "p/x"), ("p/x", "P"), ("é", "e\u0301")]
)
def test_reject_ambiguous_names(freeze, tmp_path, names):
    with pytest.raises(ValueError, match="conflicting"):
        freeze(tmp_path / "a.zip", dict.fromkeys(names, tmp_path / "missing"), {})


def test_reject_disguised_zip_and_non_json_metadata(freeze, tmp_path):
    path = tmp_path / "input.bin"
    out = tmp_path / "a.zip"
    with zipfile.ZipFile(path, "x") as archive:
        archive.writestr("old", b"content")
    with pytest.raises(ValueError, match="Nested"):
        freeze(out, {"a.json": path}, {})
    with pytest.raises(ValueError):
        freeze(out, {}, {"bad": float("nan")})
    assert not out.exists()


def test_no_overwrite_or_leftover_staging_files(freeze, tmp_path):
    out = tmp_path / "a.zip"
    out.write_bytes(b"original")
    with pytest.raises(FileExistsError):
        freeze(out, {}, {})
    assert out.read_bytes() == b"original"
    assert list(tmp_path.iterdir()) == [out]


def test_failed_verification_is_never_published(freeze, tmp_path, monkeypatch):
    monkeypatch.setattr(zipfile.ZipFile, "read", lambda *_: b"corrupted")
    with pytest.raises(ValueError, match="read-back"):
        freeze(tmp_path / "a.zip", {}, {})
    assert not list(tmp_path.iterdir())
