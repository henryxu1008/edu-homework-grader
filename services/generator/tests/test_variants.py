import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from edu_generator.contracts import GenerationRequest
from edu_generator.openai_provider import OpenAIResponsesProvider
from edu_generator.providers import FakeGenerationProvider

from edu_generator.variants import VARIANT_SCHEMA_VERSION, variant_constraint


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


@pytest.mark.parametrize(
    ("kind", "policy"), [("M1", "1"), ("M2", "2"), ("E1", "2"), ("E4", "3")]
)
def test_variant_output_is_bound_to_the_plan_not_the_policy_catalog(kind, policy):
    from openai.lib._pydantic import to_strict_json_schema
    from edu_generator.contracts import ProviderCandidatePayload
    from edu_generator.openai_provider import _configure_rule_schema

    request = _request(
        items=[
            dict(question_type=kind, difficulty_band="standard", target_difficulty=0.5)
        ],
        teacher_constraint=variant_constraint(kind, None),
        knowledge_point="selected skill",
        policy_version="2026.07",
    )
    schema = to_strict_json_schema(ProviderCandidatePayload)
    _configure_rule_schema(schema, request)
    batch = schema["properties"]["candidates"]
    assert batch["maxItems"] == batch["minItems"] == 1
    props = schema["$defs"]["GeneratedCandidate"]["properties"]
    assert props["policy_version"]["enum"] == [policy]
    assert props["objective_revision_id"]["enum"] == [
        str(request.objective_revision_id)
    ]
    assert props["knowledge_point"]["enum"] == ["selected skill"]
    assert props["question_type"]["enum"] == [kind]
    assert props["reading_material"]["type"] == ("string" if kind == "E4" else "null")
    assert props["rule_json"]["additionalProperties"] is False
    if kind.startswith("E"):
        assert props["verification_assertions"] == {"type": "null"}
    else:
        checks = schema["$defs"]["VerificationAssertions"]["properties"]
        assert checks["declared_max_score"]["enum"] == [1]
        assert checks["final_answer_mathjson"]["type"] == (
            "string" if kind == "M2" else "null"
        )
    if kind == "E4":
        points = props["rule_json"]["properties"]["scoring_points"]
        assert points["items"]["properties"]["evidence_phrases"]["maxItems"] == 1
        assert points["maxItems"] == 2
    if kind == "M1":
        assert props["rule_json"]["properties"]["tolerance"]["enum"] == [0]


@pytest.mark.parametrize(
    "topic,count",
    [
        ("Change over time", 2),
        ("Compare two details", 2),
        ("前后变化", 2),
        ("Sequence of events", 1),
        ("Purpose of an action", 1),
        ("Location detail", 1),
        ("Explicit cause", 1),
        ("Other reading skill", None),
        (None, None),
    ],
)
def test_e4_variant_schema_and_fake_are_consistent_with_the_target(topic, count):
    from openai.lib._pydantic import to_strict_json_schema
    from edu_generator.contracts import ProviderCandidatePayload
    from edu_generator.openai_provider import _configure_rule_schema

    assert VARIANT_SCHEMA_VERSION == "classroom-variants-v4"
    request = _request(
        items=[
            dict(question_type="E4", difficulty_band="standard", target_difficulty=0.5)
        ],
        knowledge_point=topic,
        teacher_constraint=variant_constraint("E4", "练" * 500),
        avoid_prompts=["Where did Ben leave his book?"],
        subject="English",
    )
    schema = to_strict_json_schema(ProviderCandidatePayload)
    _configure_rule_schema(schema, request)
    props = schema["$defs"]["GeneratedCandidate"]["properties"]
    for token in ("subject", "alternatives", "Final answer:"):
        assert token in request.teacher_constraint
        assert token in props["prompt"]["description"]
    points = props["rule_json"]["properties"]["scoring_points"]
    assert points["minItems"] == (count or 1)
    assert points["maxItems"] == (count or 2)
    assert points["items"]["additionalProperties"] is False
    fields = points["items"]["properties"]
    assert (
        set(points["items"]["required"])
        == set(fields)
        == {"id", "score", "subject", "evidence_phrases", "alternatives"}
    )
    assert fields["score"]["enum"] == ([1 / count] if count else [0.5, 1])
    assert fields["subject"]["maxLength"] == 60
    if count == 1:
        assert fields["subject"]["enum"] == [""]
    elif count == 2:
        assert fields["subject"]["minLength"] == 1
    for key, limit in [("evidence_phrases", 1), ("alternatives", 2)]:
        assert fields[key]["minItems"] == 1
        assert fields[key]["maxItems"] == limit
        assert fields[key]["items"] == {
            "type": "string",
            "minLength": 1,
            "maxLength": 180,
        }

    provider = FakeGenerationProvider(seed=4)
    candidate = provider.generate(request).candidates[0]
    assert candidate.policy_version == "3"
    rules = candidate.rule_json["scoring_points"]
    assert len(rules) == (count or 1)
    subjects = {point["subject"] for point in rules}
    assert len(subjects) == len(rules)
    final = candidate.explanation.splitlines()[-1]
    assert final.startswith("Final answer: ") and final.endswith(".")
    sentences = final.removeprefix("Final answer: ").rstrip(".").split(". ")
    assert len(sentences) == len(rules)
    for point in rules:
        assert set(point) == set(fields)
        assert point["score"] == 1 / len(rules)
        subject = point["subject"]
        assert bool(subject) == (count == 2)
        assert subject in candidate.reading_material
        (evidence,) = point["evidence_phrases"]
        assert evidence in candidate.reading_material
        assert evidence in final
        assert 1 <= len(point["alternatives"]) <= 2
        assert evidence not in point["alternatives"]
        if subject:
            assert all(
                label not in text
                for label in subjects
                for text in [evidence, *point["alternatives"]]
            )
            assert any(evidence in s.partition(subject)[2] for s in sentences)


def test_e4_non_variant_retains_v2_and_string_rule_schema():
    from openai.lib._pydantic import to_strict_json_schema
    from edu_generator.contracts import ProviderCandidatePayload
    from edu_generator.openai_provider import _configure_rule_schema

    legacy = _request(
        items=[
            dict(question_type="E4", difficulty_band="standard", target_difficulty=0.5)
        ],
        knowledge_point="Change over time",
        variant=False,
        teacher_constraint=None,
    )
    schema = to_strict_json_schema(ProviderCandidatePayload)
    _configure_rule_schema(schema, legacy)
    assert schema["$defs"]["GeneratedCandidate"]["properties"]["rule_json"] == {
        "type": "string"
    }
    original = FakeGenerationProvider(seed=4).generate(legacy).candidates[0]
    assert original.policy_version == "2"
    assert "subject" not in original.rule_json["scoring_points"][0]


def test_variant_schema_does_not_widen_production_model_policy():
    from edu_generator.contracts import ProviderFailure

    with pytest.raises(ProviderFailure) as err:
        OpenAIResponsesProvider(
            api_key="test",
            model="gpt-6.2-sol",
            base_url="https://api.openai.com/v1",
            allowed_hosts=frozenset({"api.openai.com"}),
        )
    assert err.value.code == "provider_model_not_pinned"


@pytest.mark.parametrize(
    "topic",
    [
        "有理数加减",
        "求一个数的几分之几",
        "百分数折扣",
        "算术平均数",
        "匀速运动",
        "长方形周长",
    ],
)
def test_numeric_plan_has_distinct_verified_frames_and_skips_references(topic):
    from edu_generator.numeric_forms import (
        FORMS,
        compact,
        numeric_shape,
        numeric_prompt_format,
    )

    bands = ["foundation", "standard", "standard", "standard", "stretch"]
    source = FORMS[topic][1].example
    guide = numeric_prompt_format(topic, bands, [source])
    assert source not in guide
    lines = guide.splitlines()[1:]
    assert len(lines) == len(set(lines)) == 5
    shapes = set()
    for i, line in enumerate(lines, 1):
        assert line.startswith(f"{i}. ")
        shape = numeric_shape(compact(line.split(". ", 1)[1]))
        assert shape and shape[0] == topic
        shapes.add(shape[1])
    if topic in {"百分数折扣", "长方形周长", "匀速运动"}:
        assert len(shapes) >= 3
    assert numeric_prompt_format(topic, bands, [source]) == guide


@pytest.mark.parametrize("count", range(1, 21))
def test_every_planned_position_is_numbered_without_injecting_reference_data(count):
    from edu_generator.numeric_forms import numeric_prompt_format

    guide = numeric_prompt_format(
        "匀速运动",
        ["stretch", "foundation", "standard"][:count]
        + ["standard"] * max(0, count - 3),
        ["SECRET_REFERENCE"],
    )
    assert "SECRET_REFERENCE" not in guide
    assert len({line.split(". ", 1)[1] for line in guide.splitlines()[1:]}) == count
    assert len(guide) < 1600
    assert [int(x.partition(".")[0]) for x in guide.splitlines()[1:]] == list(
        range(1, count + 1)
    )


@pytest.mark.parametrize(
    ("kind", "topic", "marker"),
    [
        ("M1", "匀速运动", "1. "),
        ("M2", "同底数幂的乘法", "整除"),
        ("E1", "Third person singular", "Use the simple present"),
        ("E4", "Change over time", "证据"),
    ],
)
def test_variant_guidance_reaches_provider_schema_only_for_variants(
    kind, topic, marker
):
    from openai.lib._pydantic import to_strict_json_schema
    from edu_generator.contracts import ProviderCandidatePayload
    from edu_generator.openai_provider import _configure_rule_schema

    req = _request(
        items=[
            dict(question_type=kind, difficulty_band="standard", target_difficulty=0.5)
        ],
        teacher_constraint=variant_constraint(kind, None),
        knowledge_point=topic,
    )
    for variant in (True, False):
        schema = to_strict_json_schema(ProviderCandidatePayload)
        _configure_rule_schema(schema, req.model_copy(update={"variant": variant}))
        prompt = schema["$defs"]["GeneratedCandidate"]["properties"]["prompt"]
        assert (marker in prompt.get("description", "")) is variant
