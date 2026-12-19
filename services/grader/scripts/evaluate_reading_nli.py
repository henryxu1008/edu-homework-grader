"""Offline comparison on synthetic English reading answers. Never invoked by the API."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path

from edu_grader.english_dependencies import SentenceTransformerSimilarity
from edu_grader.nli_model import SNAPSHOTS, LocalClassifier
from edu_grader.reading import ReadingRule, grade_reading
from edu_grader.reading_assistance import review_candidate
from edu_grader.reading_nli import MIN_ENTAILMENT, MIN_SIMILARITY, grade_trial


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
            if "deberta" in models:
                review = review_candidate(rule, text, results["deberta"])
                # Experimental scores belong only to this offline comparison.
                # The HTTP evidence contract contains neither points nor totals in marks.
                hypothetical = None if any(p.risks for p in review.points) else rule.max_score
                rows[-1]["assistance"] = review.model_dump()
                rows[-1]["hypothetical_score"] = hypothetical
                rows[-1]["scores"]["assisted"] = (
                    base.score if hypothetical is None else hypothetical
                )
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("weights", type=Path, help="Parent of mini and deberta directories")
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--teacher", action="store_true", help="Compare only E4, DeBERTa and teacher assistance"
    )
    args = parser.parse_args()
    payload = args.cases.read_bytes()
    similarity = SentenceTransformerSimilarity(
        Path(os.environ["ENGLISH_EMBEDDING_MODEL_DIRECTORY"]),
        model_id=os.environ["ENGLISH_EMBEDDING_MODEL_ID"],
        revision=os.environ["ENGLISH_EMBEDDING_MODEL_REVISION"],
        digest=os.environ["ENGLISH_EMBEDDING_MODEL_DIGEST"],
    )
    models = {} if args.teacher else {"scoped": None}
    selected = ("deberta",) if args.teacher else tuple(SNAPSHOTS)
    for key in selected:
        models[key] = LocalClassifier(args.weights / key, key)
    rows = evaluate(json.loads(payload.decode("utf-8-sig")), similarity, models)
    if not rows:
        raise ValueError("Empty evaluation")
    result = {
        "input_sha256": hashlib.sha256(payload).hexdigest(),
        "models": {k: SNAPSHOTS[k] for k in selected},
        "min_similarity": MIN_SIMILARITY,
        "min_entailment": MIN_ENTAILMENT,
        "rows": rows,
    }
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print("Answers", len(rows))
    print("Withheld", sum(r["hypothetical_score"] is None for r in rows))
    print(
        "New over-credit",
        sum(r["scores"]["assisted"] > max(r["scores"]["current"], r["expected"]) for r in rows),
    )
    for name in rows[0]["scores"]:
        errors = Counter(r["kind"] for r in rows if r["scores"][name] != r["expected"])
        print(name, len(rows) - errors.total(), "misses", dict(errors))


if __name__ == "__main__":
    main()
