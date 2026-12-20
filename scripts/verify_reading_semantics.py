"""Windows-only synthetic acceptance. Never imported by Grader or the Core API.

The fixture digest is checked before constructing a single request. An operator must
explicitly register a new synthetic set in code before any of its text can leave the host.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time

import httpx
from edu_grader.semantic_review import LocalReviewer

from edu_grader_processor_policy import assert_deidentified_text
from edu_grader.contextual_reading import JointEvidence
from edu_grader.reading_assistance import AssistanceRequest
from edu_grader.semantic_review import (
    Findings,
    INSTRUCTIONS,
    PROMPT_VERSION,
    content_for,
    reconcile,
    response_schema,
)

MODEL = "gpt-5.4-mini-2026-03-17"
LOCAL_MODEL = "reading-review"
SEALED = "53b247188992e279fff2984e97c9daedb2239ea006468c9911602239c7bb2653"
REGISTERED = frozenset(
    {
        SEALED,
        "a1dafdb3c17ea76d35ffb444df2fe1a3ac3d539bcf4749c347dd32d99a81e55f",
    }
)
TRANSPORT = Path(__file__).with_name("acceptance-responses.ps1")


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
    identity = [model, payload(content)]
    if local_sha256 is not None:
        if model != LOCAL_MODEL:
            raise ValueError("Only local predictions have a model digest")
        identity.append(model_digest(local_sha256))
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def check_identity(entry, key, model, local_sha256=None):
    if (
        entry["key"] != key
        or entry["model"] != model
        or entry.get("local_sha256") != local_sha256
    ):
        raise ValueError("Wrong prediction identity")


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
    return Findings.model_validate_json(part["text"]), {
        name: data["usage"][name] for name in ("input_tokens", "output_tokens")
    }


def read_inputs(fixture, baseline):
    raw = fixture.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest not in REGISTERED:
        raise ValueError("Unregistered synthetic fixture")
    recorded = json.loads(baseline.read_bytes())
    if recorded["input_sha256"] != digest:
        raise ValueError("Wrong baseline")
    return digest, json.loads(raw), recorded


def build_cases(items, recorded):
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
    if len(cases) != 184 or len(recorded["rows"]) != 184:
        raise ValueError("Unexpected fixture size")
    return cases


def read_cases(fixture, baseline):
    _, items, recorded = read_inputs(fixture, baseline)
    return build_cases(items, recorded)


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
        "--workers", type=int, choices=(1, 2, 3), help="Local concurrency (default 1)."
    )
    args = parser.parse_args()
    if args.official and (
        args.local_sha256 is not None or args.workers not in (None, 3)
    ):
        parser.error("Official runs use the pinned model and three workers")
    cases = read_cases(args.fixture, args.baseline)
    local = None if args.official else LocalReviewer(args.local_port)
    model = MODEL if args.official else LOCAL_MODEL
    concurrency = 3 if args.official else args.workers or 1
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
            return cached["state"]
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
        except httpx.HTTPError:
            entry["state"] = "transport_error"
        except RuntimeError as exc:
            entry["state"] = str(exc)
        except (ValueError, KeyError, TypeError, AttributeError):
            entry["state"] = "invalid_response"
        entry["seconds"] = round(time.perf_counter() - start, 3)
        state = entry["state"]
        if not state.startswith(("http_", "transport_error")):
            path.write_text(json.dumps(entry), encoding="utf8")
        return state

    with ThreadPoolExecutor(max_workers=concurrency) as workers:
        for start in range(0, len(cases), concurrency):
            batch = list(
                workers.map(run, range(start, min(start + concurrency, len(cases))))
            )
            print(start + len(batch), *batch, flush=True)
            if any(
                s
                in {
                    "http_401",
                    "http_403",
                    "http_400",
                    "http_404",
                    "http_429",
                    "transport_error",
                }
                for s in batch
            ):
                raise SystemExit("Acceptance stopped on provider error")
            if local is None and all(s != "ok" for s in batch) and len(batch) == 3:
                raise SystemExit("Three consecutive failures")


if __name__ == "__main__":
    main()
