"""Shared synthetic inputs and frozen syntax. Never load the parser during replay."""

from hashlib import sha256
from pathlib import Path

from role_dependency_examples import EXAMPLES
from test_reading_nli import rubric

from edu_grader.reading_assistance import AssistanceRequest
from edu_grader.reading_dependencies import DependencyEvidence

KINDS = ("supported", "conflict", "insufficient")
ARCHIVE = Path(__file__).with_name("fixtures") / "reading_dependencies_v1.jsonl"


def sample(case, kind):
    return AssistanceRequest(
        schema_version="reading-evidence-v2",
        reading_material=case["material"],
        prompt=case["prompt"],
        rule=rubric(("", case["anchor"], case["anchor"])),
        text=case[kind],
    )


def archived_request(index=0):
    lines = ARCHIVE.read_bytes().splitlines()
    assert len(lines) == len(EXAMPLES) * len(KINDS)
    assert (
        sha256(b"\n".join(lines)).hexdigest()
        == "69f8e40d2ee8679d4d180c249b924dc2f040099088aba5c73aacf1a0e70c1cae"
    )
    req = sample(EXAMPLES[index // len(KINDS)], KINDS[index % len(KINDS)])
    evidence = DependencyEvidence.model_validate_json(lines[index])
    evidence.validate_request(req)
    return req, evidence
