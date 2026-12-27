"""Prepare text-only, development-only syntax inputs. No model calls or v8 writes."""

from __future__ import annotations

import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
import zipfile

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "services/grader/tests/fixtures/reading_multifacts_v1.json"
)
FIXTURE_SHA256 = "33459ffe0855fdd149df29d4c5b5d14add51d630f4f8916f3a66552d80021df9"


def contrasts():
    raw = FIXTURE.read_bytes().replace(b"\r\n", b"\n")
    if sha256(raw).hexdigest() != FIXTURE_SHA256:
        raise ValueError("Changed multi-fact contrasts")
    return json.loads(raw)


def records(archive: Path, baseline: Path):
    from freeze_reading_multifacts import load_baseline

    manifest, rows = load_baseline(baseline)
    raw = archive.read_bytes()
    if sha256(raw).hexdigest() != manifest["archive_sha256"]:
        raise ValueError("Study archive differs from the frozen reference")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        reference = json.loads(z.read("summary14.json"))["rows"]
    return [(reference[r["index"]], r) for r in rows]


def inputs(pairs):
    texts = {}
    for case in contrasts():
        texts[case["question"]] = None
        texts.update(dict.fromkeys(case["passage"]))
        texts.update(dict.fromkeys(a["text"] for a in case["answers"]))
    for row, _ in pairs:
        texts[row["question"]] = None
        texts[row["answer"]] = None
        for point in row["official_points"]:
            texts.update(dict.fromkeys(point["semantic"]["source_quotes"]))
    return sorted(texts)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    cli.add_argument("baseline", type=Path)
    cli.add_argument("target", type=Path)
    args = cli.parse_args()
    texts = inputs(records(args.archive, args.baseline))
    with args.target.open("xb") as stream:
        stream.write(json.dumps(texts, ensure_ascii=False).encode())
    print(len(texts), "unique texts")
