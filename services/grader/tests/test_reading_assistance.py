"""Contract and false-credit regression tests without network or weights."""

import pytest
from fastapi.testclient import TestClient

from edu_grader import main
from edu_grader.contextual_reading import Observation, ReadingContext, TextRange
from edu_grader.english_dependencies import StaticSimilarity
from edu_grader.nli_model import LocalClassifier
from edu_grader.reading import grade_reading
from edu_grader.reading_assistance import assist_reading
from edu_grader.reading_nli import grade_trial
from test_reading_nli import ANSWER, PAIR, SIMILAR, SINGLE, Model, rubric

TRUCK = rubric(
    (
        "",
        "a delivery truck had cracked one of its support beams",
        "a delivery truck had fractured a beam supporting the bridge",
    )
)
SOUND = rubric(
    (
        "",
        "the sound was several seconds ahead of the picture",
        "the picture lagged behind the sound by a few seconds",
    )
)


class Certain:
    def scores(self, premise, hypotheses):
        return [1.0] * len(hypotheses)


@pytest.mark.parametrize(
    ("rule", "answer", "risk"),
    [
        (TRUCK, "A delivery truck had cracked one of the bridge's handrails.", "entity"),
        (SOUND, "The sound was several seconds behind the picture.", "relation"),
        (
            rubric(("", "walked three miles east", "went east for three miles")),
            "Walked three metres east.",
            "quantity",
        ),
        (
            rubric(("", "walked three miles east", "went east for three miles")),
            "Walked three miles north.",
            "relation",
        ),
        (
            rubric(("", "painted the roof green", "made the roof green")),
            "They painted the roof red.",
            "entity",
        ),
        (
            rubric(("", "put a ticket in the jar", "placed a ticket in the jar")),
            "Put a ticket in the box.",
            "entity",
        ),
        (
            rubric(("", "the fox chased the hare", "a hare fled from the fox")),
            "The hare chased the fox.",
            "relation",
        ),
        (SINGLE, "It was not true that the bell rope had snapped.", "negation"),
        (SINGLE, "Did the bell rope snap?", "uncertain"),
        (SINGLE, "Perhaps the bell rope had snapped.", "uncertain"),
        (PAIR, "Maya stood under the window. Leo stood beside the gate.", "ownership"),
        (PAIR, "Maya and Leo stood beside the gate.", "ownership"),
    ],
)
def test_certain_inference_cannot_override_a_conflict(rule, answer, risk):
    suggestion = assist_reading(rule, answer, SIMILAR, Certain())
    assert suggestion.requires_review and "score" not in suggestion.model_dump_json()
    point = suggestion.points[0]
    assert risk in point.risks and point.reason == "needs_check"
    assert "entailment_threshold" not in suggestion.model_dump_json()


@pytest.mark.parametrize(
    ("rule", "answer"),
    [
        (TRUCK, "A delivery truck had cracked one of the bridge's handrails."),
        (SOUND, "The sound was several seconds behind the picture."),
    ],
)
def test_previous_false_positives_reproduced_without_changing_the_baseline(rule, answer):
    assert grade_trial(rule, answer, SIMILAR, Certain()).score == 1
    assert assist_reading(rule, answer, SIMILAR, Certain()).points[0].risks
    assert grade_reading(rule, answer, SIMILAR).score == 0


@pytest.mark.parametrize(
    ("rule", "answer", "reason"),
    [
        (SOUND, "The picture lagged behind the sound by a few seconds.", "alternative"),
        (SOUND, "The sound was several seconds ahead of the picture.", "phrase"),
        (SINGLE, ANSWER, "supported_entailment"),
        (SINGLE, "It could not ring because the bell rope had snapped.", "cause_phrase"),
        (
            rubric(("", "the crate blocked the door", "a crate blocked the doorway")),
            "The crate was blocking the door.",
            "supported_entailment",
        ),
        (
            rubric(("", "underneath the desk", "beneath the desk")),
            "It was under the desk.",
            "supported_entailment",
        ),
    ],
)
def test_valid_rewording_and_inverse_aliases(rule, answer, reason):
    suggestion = assist_reading(rule, answer, SIMILAR, Certain())
    assert suggestion.requires_review and "score" not in suggestion.model_dump_json()
    point = suggestion.points[0]
    assert point.reason == reason and not point.risks


def test_do_not_assume_zero_for_a_missing_point():
    result = assist_reading(PAIR, "Maya was beside the gate.", SIMILAR, Certain())
    assert "score" not in result.model_dump_json()
    assert result.points[0].reason == "phrase"
    assert result.points[1].risks == ["ownership"]


def test_corrupt_local_checkpoint_rejected_before_loading_transformers(tmp_path):
    (tmp_path / "model.safetensors").write_bytes(b"bad")
    with pytest.raises(ValueError, match="checkpoint"):
        LocalClassifier(tmp_path, "deberta")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("READING_NLI_MODEL_DIRECTORY", raising=False)
    monkeypatch.setattr(main, "_load_semantic_similarity", lambda _: SIMILAR)

    class Parser:
        def extract(self, request):
            return [
                Observation(
                    ReadingContext(
                        focus="cause",
                        source=TextRange(start=0, end=26),
                        anchor=TextRange(start=0, end=25),
                    )
                )
            ]

    with TestClient(main.app) as c:
        main.app.state.reading_parser = Parser()
        yield c


PATH = "/v1/assist/reading"
BODY = {
    "schema_version": "reading-evidence-v2",
    "prompt": "Why was the bell silent?",
    "reading_material": "The bell rope had snapped.",
    "rule": SINGLE.model_dump(),
    "text": ANSWER,
}


def test_teacher_only_endpoint_disabled_by_default_without_affecting_normal_grading(client):
    assert client.post(PATH, json=BODY).status_code == 503
    assert client.get("/ready").status_code == 200
    assert main.app.state.reading_nli is None


def test_unavailable_weights_do_not_stop_service(tmp_path, monkeypatch):
    monkeypatch.setenv("READING_NLI_MODEL_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(main, "_load_semantic_similarity", lambda _: SIMILAR)
    with TestClient(main.app) as c:
        assert c.get("/ready").status_code == 200
        assert c.post(PATH, json=BODY).status_code == 503


def test_internal_service_returns_only_per_point_advice(client):
    main.app.state.reading_nli = Certain()
    response = client.post(PATH, json=BODY)
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    result = response.json()
    assert result["points"][0].pop("context")["focus"] == "cause"
    assert result == dict(
        schema_version="reading-evidence-v2",
        model="cross-encoder/nli-deberta-v3-small",
        requires_review=True,
        points=[dict(code="0", risks=[], reason="supported_entailment")],
    )
    assert ANSWER not in response.text
    main.app.state.semantic_similarity = StaticSimilarity(0.1)
    response = client.post(PATH, json=BODY)
    assert "score" not in response.text
    assert response.json()["points"][0]["risks"] == ["insufficient"]


@pytest.mark.parametrize(
    "patch",
    [
        {"text": " "},
        {"text": "x" * 4001},
        {"text": "x@school.example"},
        {"student_id": "id"},
        {"score": 1},
        {"prompt": "  "},
        {"reading_material": " "},
        {"prompt": "a@school.example"},
        {"reading_material": "a@school.example"},
        {"prompt": "X" * 10001},
        {"reading_material": "Y" * 20001},
        {"schema_version": "reading-evidence-v1"},
    ],
)
def test_reject_invalid_or_identifying_inputs(client, patch):
    model = Model()
    main.app.state.reading_nli = model
    assert client.post(PATH, json=BODY | patch).status_code == 422
    assert not model.calls


def test_failure_and_busy_model_do_not_return_scores_or_leak_diagnostics(client):
    main.app.state.reading_nli = Model(None)
    response = client.post(PATH, json=BODY)
    assert response.status_code == 503 and "disclose" not in response.text
    main.app.state.reading_nli = Certain()
    with main.app.state.reading_lock:
        assert client.post(PATH, json=BODY).status_code == 503
    assert client.post(PATH, json=BODY).status_code == 200


def test_long_paraphrase_retaining_the_object_is_not_a_single_slot_change():
    rule = TRUCK.model_copy(deep=True)
    rule.scoring_points[0].alternatives.append(
        "one of the bridge's support beams had been cracked by a delivery truck"
    )
    answer = (
        "A truck making deliveries had caused a split in one of the beams holding up the bridge."
    )
    assert not assist_reading(rule, answer, SIMILAR, Certain()).points[0].risks
    wrong = "A delivery truck had cracked one of the bridge's handrails."
    assert assist_reading(rule, wrong, SIMILAR, Certain()).points[0].risks == ["entity"]


@pytest.mark.parametrize(
    "answer", ["The bell rope had snapped.", ANSWER, "The bell rope had not snapped."]
)
def test_neither_literal_nor_semantic_evidence_can_suggest_marks(client, answer):
    main.app.state.reading_nli = Certain()
    response = client.post(PATH, json=BODY | {"text": answer})
    assert response.status_code == 200
    data = response.json()
    assert set(data) == {"model", "requires_review", "points", "schema_version"}
    assert data["requires_review"] and len(data["points"]) == 1
    assert set(data["points"][0]) == {"code", "reason", "risks", "context"}
