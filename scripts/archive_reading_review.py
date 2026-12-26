"""Create or verify a versioned, offline synthetic reading-review archive."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import tempfile
import zipfile

from edu_grader.contextual_reading import JointEvidence
from edu_grader.semantic_review import Findings, PROMPT_VERSION
from edu_grader_processor_policy import assert_deidentified_text
from summarize_reading_semantics import summarize
import verify_reading_semantics as runner

MIB = 1024 * 1024
ARCHIVE_LIMIT = 128 * MIB
PREDICTION_LIMIT = 64 * 1024
LIMITS = {
    "sealed.json": 16 * MIB,
    "protocol.md": MIB,
    "label-audit.md": MIB,
    "version.txt": 128,
    "models.json": 8192,
    "output/baseline.json": 32 * MIB,
    "summary14.json": 64 * MIB,
}
MANIFEST = "manifest.json"
PROVIDERS = {"local": "14b", "official": "official"}
SECRET = re.compile(
    r"""(?ix)\x00|-----BEGIN[\w ]*PRIVATE\ KEY-----|\b(sk-|gh[pousr]_|github_pat_)[\w-]{10,}"""
    r"""|\bbearer\s+\S+|(?:authorization|api[_-]?key|password|secret|token)["']?\s*[:=]"""
)


class ArchiveError(ValueError):
    """Only fixed, non-sensitive diagnostics may be printed by the CLI."""


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _encode(value):
    return json.dumps(
        value, sort_keys=True, allow_nan=False, ensure_ascii=False
    ).encode()


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ArchiveError("Duplicate JSON field")
    return obj


def _json(data):
    return json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique)


def _text(data):
    text = data.decode("utf-8-sig").strip()
    if not text or SECRET.search(text):
        raise ArchiveError("Unsafe or empty metadata")
    assert_deidentified_text(text)
    return text


def _filename(version):
    if not re.fullmatch(r"v[1-9]\d{0,5}(?:-r[1-9]\d{0,5})?", version, re.ASCII):
        raise ArchiveError("Expected vN or vN-rN")
    return f"reading-review-{version}.zip"


def _size(fixture):
    if _digest(fixture) not in runner.REGISTERED:
        raise ArchiveError("Unregistered synthetic fixture")
    return sum(len(item["responses"]) for item in _json(fixture))


def _prediction_names(count):
    for index in range(count):
        for provider, folder in PROVIDERS.items():
            yield index, provider, f"output/{folder}/{index:03d}.json"


def _source_files(source):
    # Never walk the run directory. Probe only named files and registered indices.
    for folder in ("", "output", "output/14b", "output/official"):
        path = source / folder
        if path.is_symlink() or path.is_junction():
            raise ArchiveError("Linked source directory")

    def read(name, limit):
        path = source / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
            raise ArchiveError(f"Missing, linked or oversized {name}")
        return path.read_bytes()

    fixture = read("sealed.json", LIMITS["sealed.json"])
    count = _size(fixture)
    files = {
        "sealed.json": fixture,
        **{n: read(n, limit) for n, limit in LIMITS.items() if n != "sealed.json"},
    }
    for _, _, name in _prediction_names(count):
        if (source / name).exists():
            files[name] = read(name, PREDICTION_LIMIT)
    return files


def _metadata(files, local_sha256):
    for name in ("protocol.md", "label-audit.md"):
        _text(files[name])
    revision = _text(files["version.txt"])
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ArchiveError("Expected full Git revision")
    models = _json(files["models.json"])
    pinned = {
        "official": runner.MODEL,
        "local_sha256": runner.model_digest(local_sha256),
        "fixture_sha256": _digest(files["sealed.json"]),
        "prompt_version": PROMPT_VERSION,
    }
    if models.keys() != pinned.keys() | {
        "local",
        "local_quantization",
        "llama_cpp",
        "baseline",
    }:
        raise ArchiveError("Unexpected model metadata")
    for key, value in models.items():
        if not isinstance(value, str) or not value.isprintable() or len(value) > 256:
            raise ArchiveError("Invalid model metadata")
        _text(value.encode())
        if key in pinned and value != pinned[key]:
            raise ArchiveError(f"Incorrect model metadata for {key}")
    return revision


def _timed(record, keys):
    seconds = record["seconds"]
    if (
        record.keys() - keys
        or type(seconds) not in (int, float)
        or not math.isfinite(seconds)
        or seconds < 0
    ):
        raise ArchiveError("Invalid timed record")


def _baseline(data):
    baseline = _json(data)
    if baseline.keys() != {"input_sha256", "embedding", "rows"}:
        raise ArchiveError("Unexpected baseline metadata")
    embedding = baseline["embedding"]
    if embedding.keys() != {"id", "revision", "digest"} or not all(
        isinstance(v, str) and re.fullmatch(r"[\w./:+-]{1,256}", v)
        for v in embedding.values()
    ):
        raise ArchiveError("Invalid embedding metadata")
    _text(_encode(embedding))
    for row in baseline["rows"]:
        _timed(row, {"seconds", "evidence"})
        evidence = JointEvidence.model_validate(row["evidence"])
        if evidence.model_dump(exclude_unset=True) != row["evidence"]:
            raise ArchiveError("Unexpected baseline evidence fields")


def _prediction(data):
    entry = _json(data)
    keys = {
        "key",
        "model",
        "local_sha256",
        "prompt_version",
        "state",
        "seconds",
        "usage",
    }
    if entry["state"] == "ok":
        keys.update({"findings", "evidence"})
    elif (
        entry["state"] in {"invalid_response", "invalid_citation"}
        and "findings" in entry
    ):
        Findings.model_validate(entry["findings"])
        keys.add("findings")
    _timed(entry, keys)
    usage = entry.get("usage", {})
    if (
        entry["prompt_version"] != PROMPT_VERSION
        or usage.keys() - {"input_tokens", "output_tokens"}
        or any(type(n) is not int or n < 0 for n in usage.values())
    ):
        raise ArchiveError("Unexpected prediction metadata")


def _manifest(archive, files, version, local_sha256):
    """Replay precisely the bytes being archived, including the fallback decision."""
    revision = _metadata(files, local_sha256)
    _baseline(files["output/baseline.json"])
    root = zipfile.Path(archive)
    result = summarize(
        root / "sealed.json",
        root / "output/baseline.json",
        root / "output/14b",
        root / "output/official",
        local_sha256,
    )
    if _encode(result) != _encode(_json(files["summary14.json"])):
        raise ArchiveError("Summary did not replay")
    expected = set(LIMITS)
    for index, provider, name in _prediction_names(result["answers"]):
        if result["rows"][index][provider + "_state"] != "unavailable_reference":
            _prediction(files[name])
            expected.add(name)
    if expected != files.keys():
        raise ArchiveError("Unexpected file or prediction for unavailable reference")
    return {
        "format": 1,
        "version": version,
        "git_sha": revision,
        "input_sha256": result["input_sha256"],
        "local_sha256": local_sha256,
        "answers": result["answers"],
        "states": result["states"],
        "sha256": {name: _digest(data) for name, data in files.items()},
    }


def create(source: Path, destination: Path, version: str, local_sha256: str):
    target = destination / _filename(version)
    if target.exists():
        raise FileExistsError(target)
    files = _source_files(source)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(zipfile.ZipInfo(name), data, zipfile.ZIP_DEFLATED)
    # zipfile.Path caches the directory index only in read mode. Rebuilding
    # thousands of paths for every prediction makes larger suites quadratic.
    with zipfile.ZipFile(buffer) as archive:
        manifest = _manifest(archive, files, version, local_sha256)
    with zipfile.ZipFile(buffer, "a") as archive:
        archive.writestr(
            zipfile.ZipInfo(MANIFEST), _encode(manifest), zipfile.ZIP_DEFLATED
        )
    data = buffer.getvalue()
    if len(data) > ARCHIVE_LIMIT:
        raise ArchiveError("Oversized archive")
    destination.mkdir(parents=True, exist_ok=True)
    # Publish atomically without clobbering a concurrently created version.
    with tempfile.NamedTemporaryFile(dir=destination, delete_on_close=False) as staging:
        staging.write(data)
        staging.flush()
        os.fsync(staging.fileno())
        staging.close()
        os.link(staging.name, target)
    return target, _digest(data)


def verify(path: Path, sha256: str):
    if path.stat().st_size > ARCHIVE_LIMIT:
        raise ArchiveError("Oversized archive")
    data = path.read_bytes()
    if _digest(data) != runner.model_digest(sha256):
        raise ArchiveError("Wrong archive SHA-256")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        infos = archive.infolist()
        if len(infos) != len(set(archive.namelist())):
            raise ArchiveError("Duplicate archive member")
        if archive.getinfo("sealed.json").file_size > LIMITS["sealed.json"]:
            raise ArchiveError("Oversized fixture")
        count = _size(archive.read("sealed.json"))
        limits = LIMITS | {
            name: PREDICTION_LIMIT for _, _, name in _prediction_names(count)
        }
        limits[MANIFEST] = 2 * MIB
        if any(
            i.filename not in limits or i.file_size > limits[i.filename] for i in infos
        ):
            raise ArchiveError("Unexpected or oversized archive member")
        raw = archive.read(MANIFEST)
        stored = _json(raw)
        if path.name != _filename(stored["version"]):
            raise ArchiveError("Wrong version filename")
        files = {i.filename: archive.read(i) for i in infos if i.filename != MANIFEST}
        replay = _manifest(archive, files, stored["version"], stored["local_sha256"])
        if raw != _encode(replay):
            raise ArchiveError("Manifest did not match archive")
        return replay


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    pack = commands.add_parser("create")
    pack.add_argument("source", type=Path)
    pack.add_argument("destination", type=Path)
    pack.add_argument("--version", required=True)
    pack.add_argument("--local-sha256", required=True, type=runner.model_digest)
    check = commands.add_parser("verify")
    check.add_argument("archive", type=Path)
    check.add_argument("--sha256", required=True, type=runner.model_digest)
    args = cli.parse_args()
    try:
        if args.command == "create":
            path, digest = create(
                args.source, args.destination, args.version, args.local_sha256
            )
            print(f"{digest}  {path.name}")
        else:
            manifest = verify(args.archive, args.sha256)
            print(json.dumps({k: v for k, v in manifest.items() if k != "sha256"}))
    except FileExistsError:
        cli.error("Version already exists. Use a new revision.")
    except ArchiveError as exc:
        cli.error(str(exc))
    except Exception as exc:
        # Never echo nested validation errors, document contents or provider data.
        cli.error(f"Archive {args.command} failed ({type(exc).__name__})")


if __name__ == "__main__":
    main()
