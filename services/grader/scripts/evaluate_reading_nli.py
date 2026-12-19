"""Offline comparison on synthetic English reading answers. Never invoked by the API."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path

from edu_grader.english_dependencies import EnglishDependencyError, SentenceTransformerSimilarity
from edu_grader.reading import ReadingRule, grade_reading
from edu_grader.reading_nli import MIN_ENTAILMENT, MIN_SIMILARITY, grade_trial

# Use only the indicated local snapshots. No executable model code or pickle files.
SNAPSHOTS = {
    "mini": (
        "cross-encoder/nli-MiniLM2-L6-H768",
        "b95119ce93d3e065de6214e38cd4a97b0f2f2c6d",
        "ec9c5b6a08b60d7a01b465c7ed44b496244dfd1bed3274c95875a74cea89ab35",
    ),
    "deberta": (
        "cross-encoder/nli-deberta-v3-small",
        "fa2804872c3b4bd748f38c0185cc85775361e735",
        "ebc79588dd73ccfb6a3f6078519cfbf512c5305384c5ea1845bc71cd32216e86",
    ),
}


class LocalClassifier:
    def __init__(self, path: Path, key: str) -> None:
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        with (path / "model.safetensors").open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != SNAPSHOTS[key][2]:
                raise ValueError("Unexpected NLI checkpoint")
        self.tokenizer = AutoTokenizer.from_pretrained(
            path, local_files_only=True, trust_remote_code=False
        )
        self.model = AutoModelForSequenceClassification.from_pretrained(
            path, local_files_only=True, trust_remote_code=False, use_safetensors=True
        ).eval()
        labels = self.model.config.label2id
        if set(labels) != {"contradiction", "entailment", "neutral"}:
            raise ValueError("Unsupported label mapping")
        self.index = labels["entailment"]

    def scores(self, premise: str, hypotheses: list[str]) -> list[float]:
        import torch

        tokens = self.tokenizer(
            [premise] * len(hypotheses),
            hypotheses,
            padding=True,
            truncation=False,
            return_tensors="pt",
        )
        if tokens["input_ids"].shape[1] > 512:
            raise EnglishDependencyError("Input would require truncation")
        with torch.inference_mode():
            return self.model(**tokens).logits.softmax(-1)[:, self.index].tolist()


def rubric(facts: list[dict]) -> ReadingRule:
    if len(facts) not in (1, 2):
        raise ValueError("Expected one or two facts")
    return ReadingRule.model_validate(
        {
            "scoring_points": [
                {
                    "id": f"p{i}",
                    "score": 1 / len(facts),
                    "subject": fact["subject"],
                    "evidence_phrases": [fact["answer"]],
                    "alternatives": fact["alternatives"],
                }
                for i, fact in enumerate(facts, 1)
            ]
        }
    )


def evaluate(questions, similarity, models):
    rows = []
    seen = set()
    for q in questions:
        if q["id"] in seen or not q["responses"]:
            raise ValueError("Duplicate item or missing answers")
        seen.add(q["id"])
        rule = rubric(q["facts"])
        for index, answer in enumerate(q["responses"], 1):
            text = answer["text"]
            base = grade_reading(rule, text, similarity)
            results = {"current": base}
            for name, model in models.items():
                results[name] = grade_trial(rule, text, similarity, model, baseline=base)
            if not all(
                r.requires_review and r.decision == "needs_review" for r in results.values()
            ):
                raise ValueError("Trial must preserve review")
            if any(s.get("nli_unavailable") for r in results.values() for s in r.signals):
                raise ValueError("Model failed, comparison incomplete")
            rows.append(
                {
                    "id": q["id"],
                    "index": index,
                    "kind": answer["kind"],
                    "expected": answer["score"],
                    "review": True,
                    "scores": {key: result.score for key, result in results.items()},
                    "signals": {key: result.signals for key, result in results.items()},
                }
            )
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("weights", type=Path, help="Parent of mini and deberta directories")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    payload = args.cases.read_bytes()
    similarity = SentenceTransformerSimilarity(
        Path(os.environ["ENGLISH_EMBEDDING_MODEL_DIRECTORY"]),
        model_id=os.environ["ENGLISH_EMBEDDING_MODEL_ID"],
        revision=os.environ["ENGLISH_EMBEDDING_MODEL_REVISION"],
        digest=os.environ["ENGLISH_EMBEDDING_MODEL_DIGEST"],
    )
    models = {"scoped": None}
    for key in SNAPSHOTS:
        models[key] = LocalClassifier(args.weights / key, key)
    rows = evaluate(json.loads(payload.decode("utf-8-sig")), similarity, models)
    if not rows:
        raise ValueError("Empty evaluation")
    result = {
        "input_sha256": hashlib.sha256(payload).hexdigest(),
        "models": SNAPSHOTS,
        "min_similarity": MIN_SIMILARITY,
        "min_entailment": MIN_ENTAILMENT,
        "rows": rows,
    }
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print("Answers", len(rows))
    for name in rows[0]["scores"]:
        errors = Counter(r["kind"] for r in rows if r["scores"][name] != r["expected"])
        print(name, len(rows) - errors.total(), "misses", dict(errors))


if __name__ == "__main__":
    main()
