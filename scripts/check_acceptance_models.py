"""Find a fixed model on the configured acceptance gateway, using synthetic inputs only."""

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree

import httpx

from edu_generator.model_snapshots import validate_immutable_openai_model_id


def main():
    url = os.environ["GENERATOR_OPENAI_BASE_URL"].rstrip("/")
    key = os.environ["OPENAI_API_KEY"]
    allowed = os.environ["GENERATOR_PROVIDER_ALLOWED_HOSTS"].split(",")
    if (
        len(allowed) != 1
        or not re.fullmatch(r"[a-zA-Z0-9.-]+", allowed[0])
        or url != f"https://{allowed[0]}/v1"
        or not key
        or os.environ.get("LIVE_OPENAI_GENERATION") != "1"
    ):
        raise SystemExit("Acceptance gateway is unavailable")
    with httpx.Client(follow_redirects=False, timeout=20) as client:
        response = client.get(
            url + "/models", headers={"Authorization": "Bearer " + key}
        )
        if response.status_code != 200:
            raise SystemExit(f"Model directory HTTP {response.status_code}")
        identifiers = {entry["id"] for entry in response.json()["data"]}
    ids = []
    for model in identifiers:
        if not re.fullmatch(
            r"gpt-(?:5(?:\.\d+)?|4\.1|4o)(?:-mini|-nano|-terra|-luna|-sol)?(?:-\d{4}-\d\d-\d\d)?",
            model,
        ):
            continue
        if model in {"gpt-5.6-sol-2026-07-09", "gpt-5.6-luna-2026-07-09", "gpt-5.5-2026-04-24"}:
            continue
        try:
            validate_immutable_openai_model_id(model)
        except ValueError:
            continue
        if model != os.environ["GENERATOR_OPENAI_MODEL"]:
            ids.append(model)
    ids.sort(reverse=True)
    ids.sort(key=lambda model: (not model[-1].isdigit(), "mini" not in model))
    print("Fixed GPT candidates:", ", ".join(ids[:20]) or "none", flush=True)
    with tempfile.TemporaryDirectory() as temp:
        for i, model in enumerate(ids[:5]):
            report = Path(temp) / f"test-{i}.xml"
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    "apps/api/tests/test_openai_generation_integration.py",
                    "-q",
                    f"--junitxml={report}",
                ],
                env={**os.environ, "GENERATOR_OPENAI_MODEL": model},
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=180,
            )
            if result.returncode == 0 and report.exists():
                cases = ElementTree.parse(report).findall(".//testcase")
                if len(cases) == 1 and all(c.find("skipped") is None for c in cases):
                    print("Passed original M1 M2 E1 E4 contract:", model, flush=True)
                    return
            status = re.search(r"Error code: (\d{3})", result.stdout)
            print(
                "Not accepted:",
                model,
                status.group(1) if status else "contract check failed",
                flush=True,
            )
    raise SystemExit("No verified alternative in this bounded check")


if __name__ == "__main__":
    main()
