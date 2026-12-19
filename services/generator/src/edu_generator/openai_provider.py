from __future__ import annotations

import json

from edu_grader_processor_policy import (
    ProcessorPolicyError,
    assert_allowed_processor_url,
)
from pydantic import ValidationError

from .contracts import (
    GeneratedCandidateEnvelope,
    GenerationRequest,
    ProviderCandidatePayload,
    ProviderFailure,
)
from .model_snapshots import validate_immutable_openai_model_id
from .prompt_templates import resolve_prompt_template
from .english_variants import english_prompt_format, reading_point_count
from .numeric_forms import numeric_prompt_format
from .variants import VARIANT_POLICIES


class OpenAIResponsesProvider:
    """OpenAI Responses adapter isolated from Core API business services."""

    provider_name = "openai"
    _validate_model_id = staticmethod(validate_immutable_openai_model_id)

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str,
        allowed_hosts: frozenset[str],
        timeout_seconds: float = 30,
    ) -> None:
        if not api_key:
            raise ProviderFailure(
                "provider_not_configured", "OPENAI_API_KEY is required"
            )
        if not model:
            raise ProviderFailure(
                "provider_not_configured", "GENERATOR_OPENAI_MODEL is required"
            )
        try:
            model = self._validate_model_id(model)
        except ValueError as exc:
            raise ProviderFailure(
                "provider_model_not_pinned",
                "OpenAI model must use an immutable model ID",
            ) from exc
        try:
            assert_allowed_processor_url(base_url, allowed_hosts)
        except ProcessorPolicyError as exc:
            raise ProviderFailure(
                "provider_url_not_allowed", "OpenAI endpoint is not allowlisted"
            ) from exc
        self.api_key = api_key
        self.model_version = model
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds

    def _create_client(self):
        from openai import OpenAI

        return OpenAI(
            api_key=self.api_key,
            base_url=self.base_url,
            timeout=self.timeout_seconds,
        )

    def generate(self, request: GenerationRequest) -> GeneratedCandidateEnvelope:
        try:
            template = resolve_prompt_template(
                request.prompt_version, [item.question_type for item in request.items]
            )
        except ValueError as exc:
            raise ProviderFailure(
                "provider_prompt_template_unavailable",
                "Prompt template is not available for this request",
            ) from exc
        try:
            request = GenerationRequest.model_validate(
                {
                    **request.model_dump(mode="python", warnings="none"),
                    "variant": request.variant,
                }
            )
        except (ValidationError, ValueError) as exc:
            raise ProviderFailure(
                "invalid_generation_request", "generation request failed validation"
            ) from exc
        request_input = json.dumps(request.model_dump(mode="json"), ensure_ascii=True)
        try:
            from openai.lib._pydantic import to_strict_json_schema
        except ImportError as exc:
            raise ProviderFailure(
                "provider_unavailable", "OpenAI provider dependency is unavailable"
            ) from exc

        try:
            client = self._create_client()
            schema = to_strict_json_schema(ProviderCandidatePayload)
            _configure_rule_schema(schema, request)
            response = client.responses.create(
                model=self.model_version,
                store=False,
                instructions=template.system_instructions,
                input=request_input,
                text={
                    "format": {
                        "type": "json_schema",
                        "name": "generated_question_candidates",
                        "strict": True,
                        # Responses accepts a schema document, not a schema-version
                        # parameter; this strict schema is cataloged as template.schema_version.
                        "schema": schema,
                    }
                },
            )
            output_text = getattr(response, "output_text", None)
            if not isinstance(output_text, str):
                raise ProviderFailure(
                    "invalid_structured_output", "OpenAI returned no structured output"
                )
            payload = ProviderCandidatePayload.model_validate(
                _decode_rule_json_strings(output_text)
            )
        except ProviderFailure:
            raise
        except ValidationError as exc:
            raise ProviderFailure(
                "invalid_structured_output",
                "OpenAI output failed structured validation",
            ) from exc
        except Exception as exc:
            raise _classify_openai_error(exc) from exc

        return GeneratedCandidateEnvelope(
            provider_name=self.provider_name,
            model_version=self.model_version,
            candidates=payload.candidates,
        )


def _closed_object(**properties: dict) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
        "required": list(properties),
    }


def _configure_rule_schema(schema: dict, request: GenerationRequest) -> None:
    """Bind routing and rule versions to the request, never a model guess."""
    properties = schema["$defs"]["GeneratedCandidate"]["properties"]
    if not request.variant:
        properties["rule_json"] = {"type": "string"}
        return
    kind = request.items[0].question_type
    schema["properties"]["candidates"].update(
        minItems=request.requested_count, maxItems=request.requested_count
    )
    properties["objective_revision_id"] = {
        "type": "string",
        "enum": [str(request.objective_revision_id)],
    }
    properties["policy_version"] = {"type": "string", "enum": [VARIANT_POLICIES[kind]]}
    properties["question_type"] = {"type": "string", "enum": [kind]}
    if request.knowledge_point:
        properties["knowledge_point"] = {
            "type": "string",
            "enum": [request.knowledge_point],
        }
    properties["reading_material"] = (
        {"type": "string", "minLength": 1, "maxLength": 8000}
        if kind == "E4"
        else {"type": "null"}
    )
    if kind in {"M1", "M2"}:
        properties["verification_assertions"] = {
            "$ref": "#/$defs/VerificationAssertions"
        }
        assertions = schema["$defs"]["VerificationAssertions"]["properties"]
        assertions["declared_max_score"] = {"type": "number", "enum": [1]}
        assertions["final_answer_mathjson"] = (
            {"type": "string", "minLength": 1, "maxLength": 1024}
            if kind == "M2"
            else {"type": "null"}
        )
    else:
        properties["verification_assertions"] = {"type": "null"}
        del schema["$defs"]["VerificationAssertions"]
    if kind == "M1":
        properties["prompt"]["description"] = numeric_prompt_format(
            request.knowledge_point,
            [item.difficulty_band for item in request.items],
            request.avoid_prompts,
        )
        properties["rule_json"] = _closed_object(
            expected={"type": "number"}, tolerance={"type": "number", "enum": [0]}
        )
        return
    if kind in {"E1", "E4"}:
        properties["prompt"]["description"] = english_prompt_format(
            kind, request.knowledge_point, request.requested_count
        )
    if kind == "E1":
        properties["rule_json"] = _closed_object(
            accepted_answers={
                "type": "array",
                "minItems": 1,
                "maxItems": 8,
                "items": {"type": "string", "minLength": 1},
            }
        )
        return
    if kind == "E4":
        count = reading_point_count(request.knowledge_point)
        subject = {"type": "string", "maxLength": 60}
        if count == 1:
            subject["enum"] = [""]
        elif count == 2:
            subject["minLength"] = 1
        scores = [0.5, 1] if count is None else [1 / count]
        phrase = {"type": "string", "minLength": 1, "maxLength": 180}
        point = _closed_object(
            id={"type": "string", "minLength": 1, "maxLength": 40},
            score={"type": "number", "enum": scores},
            evidence_phrases={
                "type": "array",
                "minItems": 1,
                "maxItems": 1,
                "items": phrase,
            },
            subject=subject,
            alternatives={
                "type": "array",
                "minItems": 1,
                "maxItems": 2,
                "items": phrase,
            },
        )
        properties["rule_json"] = _closed_object(
            scoring_points={
                "type": "array",
                "minItems": count or 1,
                "maxItems": count or 2,
                "items": point,
            }
        )
        return
    properties["prompt"]["description"] = (
        "同批逐项变换运算结构和条件，避免仅换字母或数字。保留知识点。"
        "同底数幂按正整数指数运算，使用 ^ 和 ×。除法只允许除以能整除各项系数的正整数。"
        "不得出现分式或负指数。最终最简式最多三项。"
        "周长题随难度改变边数和边长形式，只使用一个字母 x，"
        "题干写成“一个四边形的各边长分别为 x+2、x+3、2x+1、x+1，其中 x>0。用最简整式表示周长。”"
        "确保给定范围内始终能构成图形。不要输出编号。"
    )
    term = {"$ref": "#/$defs/MathJsonTerm"}
    schema["$defs"]["MathJsonTerm"] = {
        "anyOf": [
            {"type": "number"},
            {"type": "string"},
            {"type": "array", "minItems": 2, "items": term},
        ]
    }
    properties["rule_json"] = {
        "type": "object",
        "description": (
            "expected must be the fully simplified FINAL ANSWER, never the input problem. "
            "Every array starts with an operator name, including explicit Multiply."
        ),
        "additionalProperties": False,
        "properties": {
            "expected": term,
            "variables": {"type": "array", "items": {"type": "string"}, "maxItems": 10},
        },
        "required": ["expected", "variables"],
    }


def _classify_openai_error(error: Exception) -> ProviderFailure:
    error_name = type(error).__name__
    if error_name in {
        "APITimeoutError",
        "APIConnectionError",
        "RateLimitError",
        "InternalServerError",
    }:
        return ProviderFailure(
            "provider_transient_failure",
            "OpenAI request failed transiently",
            retryable=True,
        )
    return ProviderFailure("provider_request_failed", "OpenAI request failed")


def _decode_rule_json_strings(output_text: str) -> object:
    """Restore arbitrary rule objects from a strict-schema-safe string boundary."""

    try:
        payload = json.loads(output_text)
    except json.JSONDecodeError as exc:
        raise ProviderFailure(
            "invalid_structured_output", "OpenAI output failed structured validation"
        ) from exc

    if not isinstance(payload, dict):
        return payload
    candidates = payload.get("candidates")
    if not isinstance(candidates, list):
        return payload

    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        rule_json = candidate.get("rule_json")
        if not isinstance(rule_json, str):
            continue
        try:
            decoded_rule_json = json.loads(rule_json)
        except json.JSONDecodeError as exc:
            raise ProviderFailure(
                "invalid_structured_output",
                "OpenAI output failed structured validation",
            ) from exc
        if not isinstance(decoded_rule_json, dict):
            raise ProviderFailure(
                "invalid_structured_output",
                "OpenAI output failed structured validation",
            )
        candidate["rule_json"] = decoded_rule_json

    return payload
