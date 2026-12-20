"""Exercise concurrent requests through FastAPI with synthetic model responses."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from edu_grader import main
from test_semantic_review import PATH, SIMILAR, Certain, Parser, facts, finding, snapshot


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("READING_NLI_MODEL_DIRECTORY", "synthetic")
    monkeypatch.setenv("READING_REVIEW_LOCAL_PORT", "9347")
    monkeypatch.setattr(main, "_load_semantic_similarity", lambda _: SIMILAR)
    monkeypatch.setattr(main, "LocalClassifier", lambda *_: Certain())
    monkeypatch.setattr(main, "ContextParser", Parser)
    monkeypatch.setattr(main, "LocalReviewer", lambda _: Mock())
    with TestClient(main.app) as client:
        yield client


def test_busy_reviewer_leaves_baseline_available_without_queueing(client):
    started, release = Event(), Event()
    first, _ = snapshot()
    second, baseline = snapshot("Did the bell rope snap?")
    assert baseline.points[0].risks

    def slow_review(content):
        started.set()
        if not release.wait(timeout=10):
            pytest.fail("Review did not resume")
        return facts(finding())

    review = main.app.state.reading_reviewer.review
    review.side_effect = slow_review
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = pool.submit(client.post, PATH, json=first.model_dump())
        try:
            assert started.wait(timeout=5)
            concurrent = pool.submit(client.post, PATH, json=second.model_dump())
            response = concurrent.result(timeout=5)
            assert response.status_code == 200
            assert "no-store" in response.headers["cache-control"]
            assert response.json() == baseline.model_dump()
            review.assert_called_once()
        finally:
            release.set()
        assert pending.result(timeout=5).json()["schema_version"] == "reading-evidence-v3"
    recovered = client.post(PATH, json=first.model_dump())
    assert recovered.json()["schema_version"] == "reading-evidence-v3"
    assert review.call_count == 2


@pytest.mark.parametrize("failure", [TimeoutError, RuntimeError])
def test_reviewer_failure_preserves_warnings_and_releases_capacity(client, failure):
    request, baseline = snapshot("Did the bell rope snap?")
    review = main.app.state.reading_reviewer.review
    review.side_effect = [failure("private diagnostic"), facts(finding())]
    response = client.post(PATH, json=request.model_dump())
    assert response.status_code == 200
    assert response.json() == baseline.model_dump()
    recovered = client.post(PATH, json=request.model_dump())
    assert recovered.json()["schema_version"] == "reading-evidence-v3"
    assert review.call_count == 2
