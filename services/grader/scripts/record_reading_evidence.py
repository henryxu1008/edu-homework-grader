"""Record v2 evidence for synthetic evaluation with fixed local models, without labels."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import time

from fastapi.testclient import TestClient

from edu_grader.main import app
from edu_grader.contextual_reading import JointEvidence
from evaluate_reading_nli import rubric


def record(fixture: Path, destination: Path):
    raw = fixture.read_bytes()
    cases = json.loads(raw)
    rows = []
    with TestClient(app) as client:
        if app.state.reading_reviewer is not None:
            raise ValueError("The reference run requires an isolated v2 process")
        for item in cases:
            rule = rubric(item["facts"]).model_dump()
            for response in item["responses"]:
                start = time.perf_counter()
                result = client.post(
                    "/v1/assist/reading",
                    json={
                        "schema_version": "reading-evidence-v2",
                        "rule": rule,
                        "prompt": item["prompt"],
                        "reading_material": item["material"],
                        "text": response["text"],
                    },
                )
                result.raise_for_status()
                evidence = JointEvidence.model_validate(result.json())
                rows.append(
                    dict(evidence=evidence.model_dump(), seconds=time.perf_counter() - start)
                )
            print(len(rows), flush=True)
        metadata = app.state.embedding_dependency_version
    destination.write_text(
        json.dumps(
            dict(input_sha256=hashlib.sha256(raw).hexdigest(), embedding=metadata, rows=rows)
        ),
        encoding="utf8",
    )


if __name__ == "__main__":
    record(Path(sys.argv[1]), Path(sys.argv[2]))
