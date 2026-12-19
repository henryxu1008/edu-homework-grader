from __future__ import annotations

from hashlib import sha256
import json
from typing import Protocol

from .contracts import (
    GeneratedCandidateEnvelope,
    GenerationRequest,
    ProviderFailure,
)
from .english_variants import reading_target
from .variants import VARIANT_POLICIES


class GenerationProvider(Protocol):
    """A provider adapter that can return only the strict candidate envelope."""

    def generate(self, request: GenerationRequest) -> GeneratedCandidateEnvelope: ...


class FakeGenerationProvider:
    """Deterministic, local provider for contract and orchestration tests."""

    provider_name = "fake"
    model_version = "fake-v1"

    def __init__(self, *, seed: int) -> None:
        self.seed = seed

    def generate(self, request: GenerationRequest) -> GeneratedCandidateEnvelope:
        candidates = []
        source = request.avoid_prompts[0] if request.variant else None
        for ordinal, item in enumerate(request.items, start=1):
            question_type = item.question_type
            stable_value = self._stable_value(request, ordinal, source)
            rule_json = _rule_for(question_type, stable_value)
            reading_material = (
                "The student gave a complete response about the practice item."
                if question_type == "E4"
                else None
            )
            prompt = f"{request.subject} {question_type} practice item {stable_value}."
            explanation = f"Generated for {request.grade} using objective practice. Final answer: {stable_value}"
            if source and question_type == "M1":
                prompt = f"Calculate: {stable_value + 7} - 7."
            if source and question_type == "M2":
                prompt = f"化简：3x+{stable_value}-3x"
                rule_json = {"expected": stable_value, "variables": ["x"]}
            if source and question_type == "E4":
                prompt, reading_material, answer, rule_json = _reading_variant(
                    request.knowledge_point, stable_value
                )
                explanation = f"See the passage.\nFinal answer: {answer}"
            candidates.append(
                {
                    "objective_revision_id": str(request.objective_revision_id),
                    "question_type": question_type,
                    "policy_version": (
                        VARIANT_POLICIES[question_type]
                        if request.variant
                        else _default_policy_version_for(question_type)
                    ),
                    "prompt": prompt,
                    "rule_json": rule_json,
                    "explanation": explanation,
                    "knowledge_point": request.knowledge_point
                    or f"{request.subject} objective practice",
                    "difficulty": item.target_difficulty,
                    "verification_assertions": _verification_assertions(
                        question_type, rule_json, stable_value
                    ),
                    "reading_material": reading_material,
                }
            )
        return GeneratedCandidateEnvelope.from_provider_payload(
            {
                "provider_name": self.provider_name,
                "model_version": self.model_version,
                "candidates": candidates,
            }
        )

    def _stable_value(
        self, request: GenerationRequest, ordinal: int, source: str | None
    ) -> int:
        material = f"{self.seed}:{request.objective_revision_id}:{ordinal}".encode()
        if source:
            material += source.encode()
        return int.from_bytes(sha256(material).digest()[:2], "big") % 100 + 1


def _reading_variant(
    knowledge_point: str | None, number: int
) -> tuple[str, str, str, dict[str, object]]:
    target = reading_target(knowledge_point)
    setting = f"At garden {number},"
    if target == "change":
        question = f"{setting} how did the pond look before and after the rain?"
        answer = (
            "Before the rain, the pond was clear. After the rain, the pond was muddy."
        )
        passage = f"Garden {number} had a pond. {answer}"
        facts = [
            ("Before the rain", "was clear", "looked clear"),
            ("After the rain", "was muddy", "looked muddy"),
        ]
    elif target == "compare":
        question = f"{setting} what did Maya and Leo each plant?"
        answer = "Maya planted roses. Leo planted beans."
        passage = f"Two friends visited garden {number}. {answer}"
        facts = [
            ("Maya", "planted roses", "put roses in the soil"),
            ("Leo", "planted beans", "put beans in the soil"),
        ]
    else:
        passage = (
            f"{setting} Maya watered the flowers beside the pond because the soil was dry. "
            "Next she filled a bucket to wash her tools. Then she walked home."
        )
        choices = {
            "cause": (
                "why did Maya water the flowers?",
                "Maya watered the flowers because",
                "the soil was dry",
                "the ground was dry",
            ),
            "sequence": (
                "what did Maya do immediately after watering the flowers?",
                "Maya",
                "filled a bucket",
                "filled up a bucket",
            ),
            "purpose": (
                "why did Maya fill a bucket?",
                "Maya filled a bucket",
                "to wash her tools",
                "to clean her tools",
            ),
            "location": (
                "where did Maya water the flowers?",
                "Maya watered the flowers",
                "beside the pond",
                "next to the pond",
            ),
        }
        prompt, prefix, evidence, alternative = choices.get(target, choices["location"])
        question = f"{setting} {prompt}"
        answer = f"{prefix} {evidence}."
        facts = [("", evidence, alternative)]
    points = [
        {
            "id": f"p{index}",
            "score": 1 / len(facts),
            "subject": subject,
            "evidence_phrases": [evidence],
            "alternatives": [alternative],
        }
        for index, (subject, evidence, alternative) in enumerate(facts, 1)
    ]
    return question, passage, answer, {"scoring_points": points}


def _rule_for(question_type: str, stable_value: int) -> dict[str, object]:
    if question_type == "M1":
        return {"expected": stable_value, "tolerance": 0}
    if question_type == "M2":
        return {"expected": str(stable_value)}
    if question_type == "E1":
        return {"accepted_answers": [str(stable_value)]}
    if question_type == "E2":
        return {"lemma": "practice", "accepted_forms": ["practice"]}
    if question_type == "E3":
        return {"grammar_feedback_required": True}
    return {
        "scoring_points": [
            {
                "id": "complete_response",
                "evidence_phrases": ["complete response"],
                "score": 1,
            }
        ]
    }


def _verification_assertions(
    question_type: str, rule_json: dict[str, object], stable_value: int
) -> dict[str, object] | None:
    if question_type == "M1":
        return {
            "final_answer_text": str(stable_value),
            "final_answer_mathjson": None,
            "declared_max_score": 1,
        }
    if question_type == "M2":
        return {
            "final_answer_text": str(stable_value),
            "final_answer_mathjson": json.dumps(
                rule_json["expected"], separators=(",", ":")
            ),
            "declared_max_score": float(rule_json.get("max_score", 1)),
        }
    return None


def _default_policy_version_for(question_type: str) -> str:
    return {"M1": "1", "M2": "2", "E1": "2", "E2": "1", "E3": "1", "E4": "2"}[
        question_type
    ]


__all__ = ["FakeGenerationProvider", "GenerationProvider", "ProviderFailure"]
