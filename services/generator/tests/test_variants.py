import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from edu_generator.contracts import GenerationRequest
from edu_generator.openai_provider import OpenAIResponsesProvider
from edu_generator.providers import FakeGenerationProvider

from edu_generator.variants import variant_constraint


@pytest.mark.parametrize(
    "kind,field",
    [
        ("M1", "tolerance"),
        ("M2", "final_answer_mathjson"),
        ("E1", "accepted_answers"),
        ("E4", "evidence_phrases"),
    ],
)
def test_variant_guidance_is_bounded_and_specific(kind, field):
    text = variant_constraint(kind, "练" * 500)
    assert len(text) <= 1000
    assert "avoid_prompts[0]" in text
    assert "同一知识点" in text and field in text
    assert text.endswith("练" * 500)
    assert "教师补充" not in variant_constraint(kind, None)


@pytest.mark.parametrize(
    "kind,extra", [("E2", None), ("M1", "a" * 501), ("E4", "name@example.org")]
)
def test_variant_rejects_unknown_types_oversized_or_identifying_instructions(
    kind, extra
):
    with pytest.raises(ValueError):
        variant_constraint(kind, extra)


def _request(**changes):
    values = dict(
        objective_revision_id=uuid4(),
        objective_text="Combine like terms",
        difficulty_min=0.1,
        difficulty_max=0.8,
        grade="G7",
        subject="mathematics",
        items=[
            dict(question_type="M2", difficulty_band="standard", target_difficulty=0.5)
        ],
        requested_count=1,
        policy_version="2026.07",
        prompt_version="generator-v1",
        avoid_prompts=["Simplify 2x + 3x."],
        variant=True,
        teacher_constraint=variant_constraint("M2", None),
    )
    return GenerationRequest(**(values | changes))


def test_variant_needs_one_source_and_one_question_type():
    with pytest.raises(ValidationError):
        _request(avoid_prompts=[])
    with pytest.raises(ValidationError):
        _request(
            items=[
                *_request().items,
                dict(
                    question_type="M1",
                    difficulty_band="standard",
                    target_difficulty=0.5,
                ),
            ],
            requested_count=2,
        )


def test_m2_variant_uses_structured_mathjson_without_changing_normal_requests(
    monkeypatch,
):
    provider = OpenAIResponsesProvider(
        api_key="test",
        model="gpt-test-2025-08-07",
        base_url="https://api.openai.com/v1",
        allowed_hosts=frozenset({"api.openai.com"}),
    )
    sent = []

    def create(**kwargs):
        sent.append(kwargs)
        payload = json.loads(kwargs["input"])
        candidate = {
            "question_type": "M2",
            "objective_revision_id": payload["objective_revision_id"],
            "policy_version": "2",
            "prompt": "Simplify 3x + 2x + 1.",
            "rule_json": {
                "expected": ["Add", ["Multiply", 5, "x"], 1],
                "variables": ["x"],
            },
            "explanation": "Final answer: 5x+1",
            "knowledge_point": "Algebra",
            "difficulty": 0.5,
            "reading_material": None,
            "verification_assertions": {
                "final_answer_text": "5x+1",
                "declared_max_score": 1,
                "final_answer_mathjson": json.dumps(["Add", ["Multiply", 5, "x"], 1]),
            },
        }
        if len(sent) == 2:
            candidate["rule_json"] = json.dumps(candidate["rule_json"])
        return SimpleNamespace(output_text=json.dumps({"candidates": [candidate]}))

    monkeypatch.setattr(
        provider,
        "_create_client",
        lambda: SimpleNamespace(responses=SimpleNamespace(create=create)),
    )
    result = provider.generate(_request())
    normal = provider.generate(_request(variant=False, teacher_constraint=None))
    assert result.candidates[0].rule_json == normal.candidates[0].rule_json
    assert all(out["store"] is False for out in sent)
    assert "variant" not in json.loads(sent[0]["input"])
    schema, legacy = [out["text"]["format"]["schema"]["$defs"] for out in sent]
    rule = schema["GeneratedCandidate"]["properties"]["rule_json"]
    assert rule["additionalProperties"] is False
    assert rule["required"] == ["expected", "variables"]
    assert rule["properties"]["expected"] == {"$ref": "#/$defs/MathJsonTerm"}
    assert (
        schema["MathJsonTerm"]["anyOf"][-1]["items"] == rule["properties"]["expected"]
    )
    assert legacy["GeneratedCandidate"]["properties"]["rule_json"] == {"type": "string"}
    assert "MathJsonTerm" not in legacy


def test_local_variant_is_repeatable_and_solvable_without_echoing_source():
    request = _request(
        items=[
            dict(question_type="M1", difficulty_band="standard", target_difficulty=0.5)
        ],
        teacher_constraint=variant_constraint("M1", None),
        avoid_prompts=["Add two and three."],
    )
    provider = FakeGenerationProvider(seed=4)
    candidate = provider.generate(request).candidates[0]
    assert candidate == provider.generate(request).candidates[0]
    assert request.avoid_prompts[0] not in candidate.prompt
    assert str(candidate.rule_json["expected"] + 7) in candidate.prompt
