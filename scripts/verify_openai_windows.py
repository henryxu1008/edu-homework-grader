"""Run the repository's four-question check with Windows-native bearer authentication."""

import argparse
import json
from uuid import uuid4
from pathlib import Path
from runpy import run_path
import subprocess
import sys

import httpx
import openai
from pydantic import ValidationError

from edu_generator.contracts import (
    GenerationPlanItem,
    GenerationRequest,
    ProviderFailure,
)
from edu_generator.variants import VARIANT_POLICIES, variant_constraint
from edu_grader_api.policies import validate_policy
from edu_grader_api.services.generation import GENERATION_PROMPT_VERSION
from edu_grader_api.services.grader import HttpGraderClient
from edu_grader_api.services.question_fingerprints import fingerprint_prompt
from edu_generator.openai_provider import OpenAIResponsesProvider

ROOT = Path(__file__).resolve().parents[1]
API = "https://api.openai.com/v1"
MODEL = "gpt-5.4-mini-2026-03-17"
ACCEPTANCE_MODELS = (MODEL, "gpt-6.2-sol", "gpt-6.1-terra", "gpt-5.5-2026-04-23")


class WindowsTransport(httpx.BaseTransport):
    """Send the SDK's actual request through PowerShell, without loading a key in Python."""

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.method != "POST" or str(request.url) != API + "/responses":
            raise ValueError("Unexpected endpoint")
        body = json.loads(request.content)
        body["store"] = False
        result = subprocess.run(
            [
                "pwsh",
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(ROOT / "scripts/acceptance-responses.ps1"),
            ],
            input=json.dumps(body).encode("ascii"),
            capture_output=True,
            timeout=105,
            check=False,
        )
        if result.returncode:
            raise RuntimeError("PowerShell transport failed")
        status, data = result.stdout.split(b"\n", 1)
        print(f"POST api.openai.com/v1/responses HTTP {int(status)}", flush=True)
        return httpx.Response(
            int(status), content=data, headers={"Content-Type": "application/json"}
        )


class WindowsProvider(OpenAIResponsesProvider):
    @staticmethod
    def _validate_model_id(model: str) -> str:
        # A local assessment can target a named official release without
        # changing the deployed provider's immutable-snapshot policy.
        if model not in ACCEPTANCE_MODELS:
            raise ValueError("Unsupported acceptance release")
        return model

    def _create_client(self):
        return openai.OpenAI(
            api_key=self.api_key,
            base_url=API,
            max_retries=0,
            http_client=httpx.Client(transport=WindowsTransport(), trust_env=False),
        )


EXAMPLES = {
    "M1": ("Whole-number addition", "图书角有 12 本书，又买了 5 本，一共有几本？"),
    "M2": ("Combining like terms", "化简 4x − 2x + 3，写出合并同类项后的结果。"),
    "E1": (
        "Irregular past tense",
        "Complete with the past tense of go: We ___ home yesterday.",
    ),
    "E4": (
        "Identify a cause in a short passage",
        "Why did the team postpone the game?",
    ),
}


def verify_variant(provider, kind):
    topic, source = EXAMPLES[kind]
    request = GenerationRequest(
        objective_revision_id=uuid4(),
        objective_text=topic,
        knowledge_point=topic,
        difficulty_min=0.1,
        difficulty_max=0.8,
        grade="Grade 7",
        subject="mathematics" if kind.startswith("M") else "english",
        items=[
            GenerationPlanItem(
                question_type=kind, difficulty_band="standard", target_difficulty=0.45
            )
        ],
        requested_count=1,
        policy_version="2026.07",
        prompt_version=GENERATION_PROMPT_VERSION,
        teacher_constraint=variant_constraint(kind, None),
        avoid_prompts=[source],
        variant=True,
    )
    (candidate,) = provider.generate(request).candidates
    rule = candidate.rule_json
    assert (
        candidate.question_type == kind
        and candidate.objective_revision_id == request.objective_revision_id
    )
    assert abs(candidate.difficulty - 0.45) <= 0.0500001
    assert (
        fingerprint_prompt(source).normalized_hash
        != fingerprint_prompt(candidate.prompt).normalized_hash
    )
    assert candidate.policy_version == VARIANT_POLICIES[kind]
    if validate_policy(kind, candidate.policy_version, rule):
        raise AssertionError("policy_schema_invalid")
    if kind.startswith("M"):
        assertions = candidate.verification_assertions
        assert assertions and assertions.declared_max_score == 1
        assert candidate.explanation.strip().endswith(
            "Final answer: " + assertions.final_answer_text
        )
        if kind == "M2":
            answer = {
                "format": "mathjson-v1",
                "mathjson": json.loads(assertions.final_answer_mathjson),
            }
        else:
            answer = {"format": "text-v1", "text": assertions.final_answer_text}
    elif kind == "E4":
        assert candidate.reading_material and not candidate.verification_assertions
        phrases = [
            phrase
            for point in rule["scoring_points"]
            for phrase in point["evidence_phrases"]
        ]
        assert all(
            p.casefold() in candidate.reading_material.casefold() for p in phrases
        )
        answer = {
            "format": "text-v1",
            "text": candidate.explanation.partition("Final answer:")[2].strip(),
        }
    else:
        assert not candidate.verification_assertions
        answer = {"format": "text-v1", "text": rule["accepted_answers"][0]}
    grader = HttpGraderClient("http://localhost:18010")
    if kind == "M2":

        def normalize(value):
            return grader.normalize_math_answer(
                {"mathjson": value, "variables": rule.get("variables", [])}
            )

        assert normalize(rule["expected"]) == normalize(answer["mathjson"])
    result = grader.grade(kind, rule, answer, policy_version=candidate.policy_version)
    print(f"{kind}: {result.decision}, score {result.score}", flush=True)
    assert result.decision == ("needs_review" if kind == "E4" else "auto_accepted")
    assert result.score == 1
    print(
        f"{kind} variant: distinct prompt, policy and live reference grading passed",
        flush=True,
    )


def main():
    if not __debug__:
        raise RuntimeError("Acceptance requires Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=ACCEPTANCE_MODELS, default=MODEL)
    parser.add_argument("--variants", nargs="+", choices=EXAMPLES)
    args = parser.parse_args()
    provider = WindowsProvider(
        api_key="authentication-managed-by-windows",
        model=args.model,
        base_url=API,
        allowed_hosts=frozenset({"api.openai.com"}),
    )
    if args.variants:
        for kind in dict.fromkeys(args.variants):
            verify_variant(provider, kind)
    else:
        test = run_path(
            str(ROOT / "apps/api/tests/test_openai_generation_integration.py")
        )
        test["check_representative_batch"](provider)
        print(f"{args.model} M1 M2 E1 E4 contract passed")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        cause = error.__cause__
        print("Check failed:", type(error).__name__, type(cause).__name__)
        if isinstance(error, ProviderFailure):
            print("Provider:", error.code)
        if isinstance(cause, openai.APIStatusError):
            print("HTTP:", int(cause.status_code))
            if cause.code in {
                "invalid_api_key",
                "insufficient_quota",
                "model_not_found",
                "invalid_json_schema",
                "rate_limit_exceeded",
                "unsupported_country_region_territory",
                "invalid_request_error",
                "api_key_spend_limit_exceeded",
            }:
                print("API error:", cause.code)
        if isinstance(cause, ValidationError):
            print("Invalid fields:", len(cause.errors(include_input=False)))
        if isinstance(error, AssertionError):
            import traceback

            print(
                "Contract assertion line:",
                traceback.extract_tb(error.__traceback__)[-1].lineno,
            )
        sys.exit(1)
