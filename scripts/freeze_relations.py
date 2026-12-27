"""Freeze explicitly selected development evidence, without original archives."""

from __future__ import annotations

from hashlib import file_digest, sha256
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from unicodedata import normalize
import zipfile

MANIFEST = "manifest.json"
SCHEMA = "reading-relations-archive-v1"


def _check_names(names) -> None:
    files = {MANIFEST}
    folders = set()
    for name in names:
        key = normalize("NFC", name).casefold()
        parts = key.split("/")
        if (
            not name.isprintable()
            or any(char in name for char in '\\:*?"<>|')
            or any(not p or p.endswith((".", " ")) or p == MANIFEST for p in parts)
            or key.endswith(".zip")
        ):
            raise ValueError("Unsafe or reserved archive member name")
        parents = {"/".join(parts[:i]) for i in range(1, len(parts))}
        if key in files or key in folders or files.intersection(parents):
            raise ValueError("Duplicate or conflicting archive member")
        files.add(key)
        folders.update(parents)


def freeze(output: Path, members: dict[str, Path], metadata: dict) -> dict:
    """Publish one deterministic, read-back verified ZIP without replacing a file."""
    _check_names(members)
    contents = {}
    for name, path in members.items():
        data = path.read_bytes()
        if zipfile.is_zipfile(BytesIO(data)):
            raise ValueError("Nested archives are not permitted")
        contents[name] = data
    files = {name: sha256(raw).hexdigest() for name, raw in contents.items()}
    manifest = (
        json.dumps(
            dict(schema_version=SCHEMA, files=files, metadata=metadata),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode()
        + b"\n"
    )
    contents[MANIFEST] = manifest

    output.parent.mkdir(parents=True, exist_ok=True)
    # Same-directory hard-link publication follows archive_reading_review.create.
    with NamedTemporaryFile(dir=output.parent, delete_on_close=False) as staging:
        with zipfile.ZipFile(staging, "w") as archive:
            for name in sorted(contents):
                # Fixed DOS epoch, platform and storage independent of zlib versions.
                info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                archive.writestr(info, contents[name], compress_type=zipfile.ZIP_STORED)
        staging.flush()
        os.fsync(staging.fileno())
        with zipfile.ZipFile(staging) as archive:
            if archive.namelist() != sorted(contents) or any(
                archive.read(name) != data for name, data in contents.items()
            ):
                raise ValueError("Development archive failed read-back verification")
        staging.seek(0)
        result = dict(
            sha256=file_digest(staging, "sha256").hexdigest(),
            manifest_sha256=sha256(manifest).hexdigest(),
            bytes=os.fstat(staging.fileno()).st_size,
        )
        staging.close()
        os.link(staging.name, output)
    return result
