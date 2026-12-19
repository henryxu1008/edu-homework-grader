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
)

MODEL = "gpt-5.4-mini-2026-03-17"
SEALED = "53b247188992e279fff2984e97c9daedb2239ea006468c9911602239c7bb2653"
TRANSPORT = Path(__file__).with_name("acceptance-responses.ps1")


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
                "schema": Findings.model_json_schema(),
            }
        },
    }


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


def read_cases(fixture, baseline):
    raw = fixture.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SEALED:
        raise ValueError("Unregistered synthetic fixture")
    recorded = json.loads(baseline.read_bytes())
    if recorded["input_sha256"] != SEALED:
        raise ValueError("Wrong baseline")
    cases = []
    for item in json.loads(raw):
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("output", type=Path)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--official", action="store_true")
    modes.add_argument("--local-port", type=int)
    args = parser.parse_args()
    cases = read_cases(args.fixture, args.baseline)
    local = None if args.official else LocalReviewer(args.local_port)
    model = MODEL if args.official else "reading-review"
    args.output.mkdir(parents=True, exist_ok=True)

    def run(index):
        path = args.output / f"{index:03d}.json"
        req, old = cases[index]
        try:
            content = content_for(req, old)
        except ValueError:
            return "unavailable_reference"
        key = hashlib.sha256(
            json.dumps([model, payload(content)], sort_keys=True).encode()
        ).hexdigest()
        if path.exists():
            cached = json.loads(path.read_bytes())
            if cached["key"] != key:
                raise ValueError("Cache mismatch")
            return cached["state"]
        start = time.perf_counter()
        entry = dict(key=key, model=model, prompt_version=PROMPT_VERSION)
        try:
            verdict, usage = (
                official(content) if local is None else (local.review(content), {})
            )
            entry.update(usage=usage, findings=verdict.model_dump())
            entry["evidence"] = reconcile(req, old, verdict).model_dump()
            entry["state"] = "ok"
        except RuntimeError as exc:
            entry["state"] = str(exc)
        except (
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            TimeoutError,
            httpx.HTTPError,
            subprocess.TimeoutExpired,
        ):
            entry["state"] = "invalid_response"
        entry["seconds"] = round(time.perf_counter() - start, 3)
        state = entry["state"]
        if not state.startswith(("http_", "transport_error")):
            path.write_text(json.dumps(entry), encoding="utf8")
        return state

    with ThreadPoolExecutor(max_workers=3 if local is None else 1) as workers:
        for start in range(0, len(cases), 3):
            batch = list(workers.map(run, range(start, min(start + 3, len(cases)))))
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
