"""Paired replay of public synthetic and private unblinded local event evidence."""

from __future__ import annotations

import argparse
from collections import Counter
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
from statistics import median

import capture_multifact_syntax
import event_alignment
from event_evidence import consensus, measure, validate
import event_inputs
import event_pairs
from event_roles import corroborate
import event_transfer
import multifact_inputs

# Digests are external to the private directory. Missing evidence is never re-inferred.
PINS = {
    "pairs": "98b9cb7cdb7eec90e8896431588f062b9005fc8857c31797cf27f200ba619bf4",
    "gliner": "4ff450e460d692621e36e563a7ca3a79e261fd33543df004b5b78420d539ca15",
    "coref": "4d4c48ae93e2330035a6c310eb1364350e90fc046adc82cc94afff27727daf63",
    "qwen": "87771e9347a8e444037c8f69777181a7e4b83875a269f3c804c92f77a950c516",
    "basic": "a36d4b1a7023c280ca9a06609bf053fd59d82b67ddcc7175c62a215df870a717",
    "trf": "900edbd47eed1787681ccdc7b6bc210654d9a41c3035caf3b79294a5e0babdd2",
}
ENGINES = ("gliner", "coref", "qwen")


def encode(data):
    return (
        json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode()


def index(rows, texts):
    if [r["text"] for r in rows] != texts or len(set(texts)) != len(texts):
        raise ValueError("Missing, duplicated or reordered observations")
    for row in rows:
        validate(row)
    return {r["text"]: r for r in rows}


def captured(directory, texts):
    results, metadata = {}, {}
    for key in ENGINES:
        raw = (directory / (key + ".json")).read_bytes()
        if sha256(raw).hexdigest() != PINS[key]:
            raise ValueError("Unexpected capture digest")
        doc = json.loads(raw)
        rows = doc.pop("rows")
        if doc["input_sha256"] != event_inputs.INPUT_SHA256:
            raise ValueError("Unexpected input identity")
        results[key] = index(rows, texts)
        metadata[key] = {k: doc[k] for k in ("engine", "model", "revision", "version")}
        metadata[key]["states"] = dict(Counter(r.get("status", "ok") for r in rows))
        if key == "qwen":
            times = sorted(r["seconds"] for r in rows)
            metadata[key].update(
                median=median(times),
                p95=times[ceil(0.95 * len(times)) - 1],
                maximum=times[-1],
                over_seven_seconds=sum(x > 7 for x in times),
            )
        elif key == "gliner":
            metadata[key]["timing_seconds"] = doc["timing_seconds"]
        else:
            metadata[key]["seconds"] = doc["seconds"]
    basic = capture_multifact_syntax.load(
        directory / "basic.json", texts, PINS["basic"]
    )
    return results, basic, metadata


def project(rows, syntax):
    """Export only the 30 independent synthetic inputs. No loader for private traces in CI."""
    subset = [c["text"] for c in event_inputs.freeze()]
    return {
        "version": "event-projection-v1",
        "gold_sha256": event_inputs.FIXTURE_SHA256,
        "sources": {k: PINS[k] for k in (*ENGINES, "basic")},
        "rows": {
            k: [
                {key: rows[k][t][key] for key in ("text", "events", "links")}
                | {"status": rows[k][t].get("status", "ok")}
                for t in subset
            ]
            for k in ENGINES
        },
        "syntax": {t: syntax[t] for t in subset},
    }


def resolutions(rows, basic):
    return {
        t: consensus(
            t, tokens, validate(rows["qwen"][t])[1], validate(rows["coref"][t])[1]
        )
        for t, tokens in basic.items()
    }


def annotated(cases, rows, basic):
    agreed = resolutions(rows, basic)
    report = {}
    for k in ("gliner", "qwen"):
        events = rows[k]
        links = {t: validate(r)[1] for t, r in rows["coref"].items()}
        strict = {
            t: dict(
                r, events=[f for f in r["events"] if corroborate(t, basic[t], tuple(f))]
            )
            for t, r in events.items()
        }
        report[k] = {
            "raw": measure(cases, events),
            "with_coref": measure(cases, events, links),
            "with_agreement": measure(cases, events, agreed),
            "checked_with_agreement": measure(cases, strict, agreed),
        }
    return report


def replay(archive, baseline, directory, trf, output):
    if output.exists():
        raise FileExistsError(output)
    texts, cases = event_inputs.collect(archive, baseline)
    rows, basic, metadata = captured(directory, texts)
    syntax = capture_multifact_syntax.load(
        trf,
        multifact_inputs.inputs(multifact_inputs.records(archive, baseline)),
        PINS["trf"],
    )
    report = {
        "version": "reading-event-study-v1",
        "purpose": "unblinded development only",
        "sources": PINS,
        "input_sha256": event_inputs.INPUT_SHA256,
        "fixture_sha256": event_inputs.FIXTURE_SHA256,
        "documents": len(texts),
        "models": metadata,
        "transfer": {},
        "historical": {},
        "annotated": annotated(event_inputs.freeze(), rows, basic),
    }
    agreed = resolutions(rows, basic)
    files = {"synthetic.json": encode(project(rows, basic))}
    baselines = {}
    for k in ("gliner", "qwen"):
        # The legacy transfer audit re-binds repeated verbs and amounts inside
        # each source clause. Do not discard these before local span checking.
        raw = {t: [tuple(e) for e in r["events"]] for t, r in rows[k].items()}
        metrics, trace = event_transfer.evaluate(raw, syntax)
        report["transfer"][k] = metrics
        files[k + "-transfer.jsonl"] = b"".join(map(encode, trace))
        historical, trace = event_alignment.development(cases, rows[k], syntax, agreed)
        if (
            historical["original_points"],
            historical["prior_recovered"],
            historical["residual_points"],
            historical["swapped_answers"],
        ) != (102, 1, 101, 36):
            raise ValueError("Development reference changed")
        report["historical"][k] = historical
        baselines[k] = [
            {
                "index": item["index"],
                "decisions": [
                    {key: d[key] for key in ("previous", "path")}
                    for d in item["decisions"]
                ],
            }
            for item in trace
        ]
        files[k + "-history.jsonl"] = b"".join(map(encode, trace))
    paired = (directory / "pairs.json").read_bytes()
    if sha256(paired).hexdigest() != PINS["pairs"]:
        raise ValueError("Unexpected paired evidence")
    pair_data = json.loads(paired)
    if baselines["gliner"] != baselines["qwen"]:
        raise ValueError("Model-dependent reference path")
    report["paired"], traces = event_pairs.measure(cases, pair_data, baselines["qwen"])
    times = sorted(row["seconds"] for row in pair_data["rows"])
    report["paired_run"] = dict(
        input_sha256=pair_data["input_sha256"],
        requests=len(times),
        median=median(times),
        p95=times[ceil(0.95 * len(times)) - 1],
        maximum=times[-1],
        over_seven_seconds=sum(x > 7 for x in times),
        states=dict(Counter(row["status"] for row in pair_data["rows"])),
    )
    files["paired-history.jsonl"] = b"".join(map(encode, traces))
    report["files"] = {k: sha256(v).hexdigest() for k, v in files.items()}
    files["report.json"] = encode(report)
    output.mkdir(exist_ok=False)
    for name, data in files.items():
        with (output / name).open("xb") as stream:
            stream.write(data)
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("archive", "baseline", "directory", "trf", "output"):
        cli.add_argument(key, type=Path)
    result = replay(**vars(cli.parse_args()))
    print(
        json.dumps(
            {k: result[k] for k in ("models", "historical", "transfer")}, indent=2
        )
    )
