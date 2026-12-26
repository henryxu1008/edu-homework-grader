"""Windows-only synthetic acceptance. Never imported by Grader or the Core API.

The fixture digest is checked before constructing a single request. An operator must
explicitly register a new synthetic set in code before any of its text can leave the host.
"""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
from queue import SimpleQueue
import re
import subprocess
import time

import httpx

from edu_grader_processor_policy import assert_deidentified_text
from edu_grader.contextual_reading import JointEvidence
from edu_grader.reading_assistance import AssistanceRequest
from edu_grader.reading_local import local_payload
from edu_grader.semantic_review import (
    decode_findings,
    INSTRUCTIONS,
    LocalReviewer,
    PROMPT_VERSION,
    _lines,
    content_for,
    reconcile,
    response_schema,
)

MODEL = "gpt-5.4-mini-2026-03-17"
LOCAL_MODEL = "reading-review"
SEALED = "53b247188992e279fff2984e97c9daedb2239ea006468c9911602239c7bb2653"
LARGE_SEALED = "8f8cc361ce3b903b4056c71c360a714bf842335e41843e234ade955147556afb"
CITATION_SEALED = "b9e39a79231c77685ec36fdeba273d1c8a733ef195e04e8edcb26b5f1f0a86db"
FOLLOWUP_SEALED = "6c46beaf6db6ddf76c726418fbf3c6a96a498f4a5d84dcf90c0d74d0e7e452aa"
STRUCTURED_SEALED = "02535c79f913b20ebaecff5a9e31a62a409bc2d05ca9cfd9326bc64478756ddd"
EXPANDED_SEALED = (FOLLOWUP_SEALED, STRUCTURED_SEALED)
REGISTERED = frozenset(
    {
        SEALED,
        "a1dafdb3c17ea76d35ffb444df2fe1a3ac3d539bcf4749c347dd32d99a81e55f",
        LARGE_SEALED,
        CITATION_SEALED,
        *EXPANDED_SEALED,
    }
)
GROUPS = ("A", "B", "C")
SINGLE_LABELS = {
    "standard": 1,
    "paraphrase": 1,
    "relation": 0,
    "negation": 0,
    "foil": 0,
    "echo": 0,
    "unrelated": 0,
}
PAIRED_LABELS = SINGLE_LABELS | {"swapped": 0, "partial": 0.5}
TRANSPORT = Path(__file__).with_name("acceptance-responses.ps1")
STOP_STATES = {
    "http_400",
    "http_401",
    "http_403",
    "http_404",
    "http_429",
    "transport_error",
}
PROVIDER_ERRORS = {
    "transport_error",
    "invalid_transport_response",
    "incomplete_or_different_model",
    "no_structured_output",
}


def model_digest(value: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("Expected a lowercase SHA-256 digest")
    return value


def payload(content):
    assert_deidentified_text(content)
    return {
        "model": MODEL,
        "instructions": INSTRUCTIONS,
        "input": content,
        "store": False,
        "reasoning": {"effort": "low"},
        "max_output_tokens": 1100,
        "text": {
            "format": {
                "type": "json_schema",
                "name": "reading_review",
                "strict": True,
                "schema": response_schema(content),
            }
        },
    }


def prediction_key(model, content, local_sha256=None):
    # Preserve the original key for official and legacy unlabelled local attempts.
    if local_sha256 is None:
        identity = [model, payload(content)]
    else:
        if model != LOCAL_MODEL:
            raise ValueError("Only local predictions have a model digest")
        assert_deidentified_text(content)
        identity = [model, local_payload(content), model_digest(local_sha256), PROMPT_VERSION]
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def check_identity(entry, key, model, local_sha256=None):
    if (
        entry["key"] != key
        or entry["model"] != model
        or entry.get("local_sha256") != local_sha256
    ):
        raise ValueError("Wrong prediction identity")
    if entry["state"] not in PROVIDER_ERRORS | {
        "ok",
        "invalid_citation",
        "invalid_response",
        "timeout",
    }:
        raise ValueError("Unknown cached prediction state")


def official(content):
    """One input, no conversations, tools or credentials in logs."""
    body = payload(content)
    result = subprocess.run(
        [
            "pwsh",
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(TRANSPORT),
            "-ReadingReview",
        ],
        input=json.dumps(body).encode("ascii"),
        capture_output=True,
        timeout=105,
        check=False,
    )
    if result.returncode:
        raise RuntimeError("transport_error")
    status, raw = result.stdout.split(b"\n", 1)
    if not status.strip().isdigit():
        raise RuntimeError("invalid_transport_response")
    if int(status) != 200:
        raise RuntimeError(f"http_{int(status)}")
    data = json.loads(raw)
    if data["status"] != "completed" or data["model"] != MODEL:
        raise RuntimeError("incomplete_or_different_model")
    (message,) = [item for item in data["output"] if item["type"] == "message"]
    (part,) = message["content"]
    if part["type"] != "output_text":
        raise RuntimeError("no_structured_output")
    return decode_findings(content, part["text"]), {
        name: data["usage"][name] for name in ("input_tokens", "output_tokens")
    }


def validate_large_fixture(items, *, annotated=False, expanded=False):
    """Check the registered design independently of any predictions."""
    if expanded and not annotated:
        raise ValueError("Missing per-point annotations")
    singles, pairs = (26, 18) if annotated else (12, 8)
    if expanded:
        singles, pairs = 52, 36
        for fields in (
            [t["material"] for t in items],
            [t["prompt"] for t in items],
            [a["text"] for t in items for a in t["responses"]],
        ):
            unique = {re.sub("[^a-z0-9]", "", x.lower()) for x in fields}
            if "" in unique or len(unique) != len(fields):
                raise ValueError("Blank or repeated synthetic text")
    ids = {f"{group}{i:02d}" for group in GROUPS for i in range(1, singles + pairs + 1)}
    if len(items) != len(ids) or {item["id"] for item in items} != ids:
        raise ValueError("Unexpected question IDs")
    counts = Counter()
    partials = Counter()
    for item in items:
        facts = item["facts"]
        if len(facts) not in (1, 2):
            raise ValueError("Unexpected number of facts")
        group = item["id"][0]
        counts[group, len(facts)] += 1
        if annotated:
            if (int(item["id"][1:]) <= singles) != (len(facts) == 1):
                raise ValueError("Unexpected question composition")
            passage = [
                item["material"][s.start : s.end] for s in _lines(item["material"])
            ]
        for fact in facts:
            if (
                not fact["answer"].strip()
                or item["material"].count(fact["answer"]) != 1
            ):
                raise ValueError("Missing or ambiguous literal anchor")
            if annotated:
                lines = fact.get("lines")
                if (
                    not isinstance(lines, list)
                    or not 1 <= len(lines) <= 3
                    or any(
                        type(n) is not int or not 1 <= n <= len(passage) for n in lines
                    )
                    or lines != sorted(set(lines))
                    or not any(fact["answer"] in passage[n - 1] for n in lines)
                ):
                    raise ValueError("Invalid required lines")
        labels = SINGLE_LABELS if len(facts) == 1 else PAIRED_LABELS
        answers = item["responses"]
        if len(answers) != len(labels) or {a["kind"] for a in answers} != labels.keys():
            raise ValueError("Unexpected answer kinds")
        for answer in answers:
            score = answer.get("score")
            index = answer.get("supported_index")
            if type(score) not in (int, float) or score != labels[answer["kind"]]:
                raise ValueError("Wrong answer label")
            if answer["kind"] == "partial":
                if type(index) is not int or index not in (0, 1):
                    raise ValueError("Wrong partial label")
                partials[group, index] += 1
            elif index is not None:
                raise ValueError("Unexpected partial label")
    if any(counts[g, 1] != singles or counts[g, 2] != pairs for g in GROUPS):
        raise ValueError("Unexpected group composition")
    if annotated and any(partials[g, i] != pairs // 2 for g in GROUPS for i in (0, 1)):
        raise ValueError("Unbalanced partial labels")


def read_inputs(fixture, baseline):
    raw = fixture.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest not in REGISTERED:
        raise ValueError("Unregistered synthetic fixture")
    items = json.loads(raw)
    if digest in (LARGE_SEALED, CITATION_SEALED, *EXPANDED_SEALED):
        validate_large_fixture(
            items, annotated=digest != LARGE_SEALED, expanded=digest in EXPANDED_SEALED
        )
    recorded = json.loads(baseline.read_bytes())
    if recorded["input_sha256"] != digest:
        raise ValueError("Wrong baseline")
    return digest, items, recorded


def build_cases(items, recorded):
    size = {LARGE_SEALED: 468, CITATION_SEALED: 1032, **dict.fromkeys(EXPANDED_SEALED, 2064)}.get(
        recorded["input_sha256"], 184
    )
    if len(recorded["rows"]) != size or sum(len(q["responses"]) for q in items) != size:
        raise ValueError("Unexpected fixture size")
    cases = []
    for item in items:
        facts = item["facts"]
        rule = {
            "scoring_points": [
                dict(
                    id=f"p{i}",
                    score=1 / len(facts),
                    subject=f["subject"],
                    evidence_phrases=[f["answer"]],
                    alternatives=f["alternatives"],
                )
                for i, f in enumerate(facts, 1)
            ]
        }
        for a in item["responses"]:
            req = AssistanceRequest(
                schema_version="reading-evidence-v2",
                rule=rule,
                prompt=item["prompt"],
                reading_material=item["material"],
                text=a["text"],
            )
            old = JointEvidence.model_validate(recorded["rows"][len(cases)]["evidence"])
            cases.append((req, old))
    return cases


def read_cases(fixture, baseline, model=None, local_sha256=None):
    digest, items, recorded = read_inputs(fixture, baseline)
    if (
        digest in (CITATION_SEALED, *EXPANDED_SEALED)
        and model == LOCAL_MODEL
        and local_sha256 is None
    ):
        raise ValueError("Annotated local runs require --local-sha256")
    return build_cases(items, recorded)


def run_cases(run, count, concurrency, *, is_official):
    """Keep a bounded window of independent requests. Stop before refilling on errors."""
    with ThreadPoolExecutor(max_workers=concurrency) as workers:
        # FIFO keeps the failure threshold in completion order, even if several
        # calls finish while we are writing progress.
        done = SimpleQueue()
        submitted = completed = failures = 0
        while completed < count:
            while submitted < count and submitted - completed < concurrency:
                workers.submit(run, submitted).add_done_callback(done.put)
                submitted += 1
            states = [done.get().result()]
            while not done.empty():
                states.append(done.get().result())
            completed += len(states)
            print(completed, *states, flush=True)
            if STOP_STATES.intersection(states):
                raise SystemExit("Acceptance stopped on provider error")
            if is_official:
                for state in states:
                    # Only fresh provider attempts participate in the circuit
                    # breaker. A missing v2 anchor can affect a whole question.
                    if state == "unavailable_reference" or state.startswith("cached_"):
                        continue
                    failures = 0 if state == "ok" else failures + 1
                    if failures == 3:
                        raise SystemExit("Three consecutive failures")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("output", type=Path)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--official", action="store_true")
    modes.add_argument("--local-port", type=int)
    parser.add_argument(
        "--local-sha256",
        type=model_digest,
        help="Operator-supplied SHA-256 of the local model file (omit for legacy runs).",
    )
    parser.add_argument(
        "--workers",
        type=int,
        choices=range(1, 6),
        help="Local concurrency 1–3 (default 1), official 3–5 (default 3).",
    )
    args = parser.parse_args()
    if args.official and (
        args.local_sha256 is not None or args.workers not in (None, 3, 4, 5)
    ):
        parser.error("Official runs use the pinned model and 3–5 workers")
    if not args.official and args.workers not in (None, 1, 2, 3):
        parser.error("Local runs use 1–3 workers")
    model = MODEL if args.official else LOCAL_MODEL
    cases = read_cases(args.fixture, args.baseline, model, args.local_sha256)
    local = None if args.official else LocalReviewer(args.local_port)
    concurrency = args.workers or (3 if args.official else 1)
    args.output.mkdir(parents=True, exist_ok=True)

    def run(index):
        path = args.output / f"{index:03d}.json"
        req, old = cases[index]
        try:
            content = content_for(req, old)
        except ValueError:
            return "unavailable_reference"
        key = prediction_key(model, content, args.local_sha256)
        if path.exists():
            cached = json.loads(path.read_bytes())
            check_identity(cached, key, model, args.local_sha256)
            return "cached_" + cached["state"]
        start = time.perf_counter()
        entry = dict(key=key, model=model, prompt_version=PROMPT_VERSION)
        if args.local_sha256 is not None:
            entry["local_sha256"] = args.local_sha256
        try:
            verdict, usage = (
                official(content) if local is None else (local.review(content), {})
            )
            entry.update(usage=usage, findings=verdict.model_dump())
            try:
                entry["evidence"] = reconcile(req, old, verdict).model_dump()
            except ValueError as exc:
                if str(exc) != "Invalid evidence attribution":
                    raise
                entry["state"] = "invalid_citation"
            else:
                entry["state"] = "ok"
        except (TimeoutError, httpx.TimeoutException, subprocess.TimeoutExpired):
            entry["state"] = "timeout"
        except httpx.HTTPStatusError as exc:
            entry["state"] = f"http_{exc.response.status_code}"
        except (httpx.HTTPError, OSError):
            entry["state"] = "transport_error"
        except RuntimeError as exc:
            code = str(exc)
            if code in PROVIDER_ERRORS or re.fullmatch(r"http_[1-5][0-9]{2}", code):
                entry["state"] = code
            else:
                entry["state"] = "transport_error"
        except (ValueError, KeyError, TypeError, AttributeError):
            entry["state"] = "invalid_response"
        entry["seconds"] = round(time.perf_counter() - start, 3)
        state = entry["state"]
        if not state.startswith(("http_", "transport_error")):
            pending = path.with_suffix(".tmp")
            pending.write_text(json.dumps(entry), encoding="utf8")
            pending.replace(path)
        return state

    run_cases(run, len(cases), concurrency, is_official=args.official)


if __name__ == "__main__":
    main()
