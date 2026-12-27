"""Local syntax component tests only. No NLI, embedding or review clients."""

import pytest
from role_dependency_examples import EXAMPLES
from triad_sample import KINDS, sample

from edu_grader.contextual_reading import ContextParser
from edu_grader.reading_dependencies import dump_dependencies, load_dependencies


@pytest.fixture(scope="module")
def parser():
    pytest.importorskip("en_core_web_sm")
    return ContextParser()


@pytest.mark.parametrize("index", range(len(EXAMPLES) * len(KINDS)))
def test_retain_three_original_documents_without_changing_legacy_observations(
    parser, index, tmp_path
):
    req = sample(EXAMPLES[index // len(KINDS)], KINDS[index % len(KINDS)])
    observations, record = parser.extract_with_dependencies(req)
    assert observations[0].context.anchor == record.anchors[0]
    assert record.question.tokens and record.source.tokens and record.answer.tokens
    path = tmp_path / f"{index:02}.json"
    checksum = dump_dependencies(path, req, record)
    assert load_dependencies(path, req, checksum) == record


def test_same_original_docs_for_legacy_and_new_extraction(parser, monkeypatch):
    req = sample(EXAMPLES[0], "supported")
    req.reading_material = "  🌲 " + req.reading_material
    docs = parser._documents(req)
    calls = []

    def capture(request):
        calls.append(request)
        return docs

    monkeypatch.setattr(parser, "_documents", capture)
    prior = parser.extract(req)
    observations, record = parser.extract_with_dependencies(req)
    assert len(calls) == 2 and prior == observations
    span = record.anchors[0]
    assert req.reading_material[span.start : span.end] == EXAMPLES[0]["anchor"]
