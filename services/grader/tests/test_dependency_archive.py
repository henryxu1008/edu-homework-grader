"""Adversarial checks against one frozen synthetic parse. No parser or weights required."""

from hashlib import sha256
import json
import re

import pytest
from triad_sample import archived_request

from edu_grader.reading_dependencies import dump_dependencies, load_dependencies


@pytest.fixture
def archive(tmp_path):
    request, evidence = archived_request()
    path = tmp_path / "dependencies.json"
    digest = dump_dependencies(path, request, evidence)
    return path, request, evidence, digest


def _reject(path, request, payload):
    # Check structural validation independently of the externally supplied digest.
    raw = (
        payload
        if isinstance(payload, bytes)
        else json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    )
    path.write_bytes(raw)
    with pytest.raises(ValueError):
        load_dependencies(path, request, sha256(raw).hexdigest())


def test_round_trip_binds_the_exact_file_and_rejects_a_different_receipt(archive):
    path, request, evidence, digest = archive
    assert sha256(path.read_bytes()).hexdigest() == digest
    assert load_dependencies(path, request, digest) == evidence
    wrong = ("1" if digest[0] == "0" else "0") + digest[1:]
    with pytest.raises(ValueError):
        load_dependencies(path, request, wrong)


def test_second_write_cannot_replace_the_first_snapshot(archive):
    path, request, evidence, _ = archive
    original = path.read_bytes()
    with pytest.raises((ValueError, FileExistsError)):
        dump_dependencies(path, request, evidence)
    assert path.read_bytes() == original


@pytest.mark.parametrize("field", ["prompt", "reading_material", "text"])
def test_same_length_change_to_any_input_invalidates_the_snapshot(archive, field):
    path, request, _, digest = archive
    text = getattr(request, field)
    replacement = ("X" if text[0] != "X" else "Y") + text[1:]
    changed = request.model_copy(update={field: replacement})
    with pytest.raises(ValueError):
        load_dependencies(path, changed, digest)


def test_reusing_identical_text_with_a_different_rubric_is_rejected(archive):
    path, request, _, digest = archive
    revised = request.model_copy(deep=True)
    revised.rule.scoring_points[0].id = "changed-point"
    with pytest.raises(ValueError):
        load_dependencies(path, revised, digest)


@pytest.mark.parametrize(
    "field,value",
    [
        ("schema_version", "reading-evidence-v2"),
        ("schema_version", "reading-evidence-v3"),
        ("spacy_version", "0.0.0"),
        ("model", "other_parser"),
        ("model_version", "0.0.0"),
        ("request_sha256", "0" * 64),
    ],
)
def test_wrong_contract_parser_or_request_with_fresh_file_digest(archive, field, value):
    path, request, evidence, _ = archive
    _reject(path, request, evidence.model_dump(mode="json") | {field: value})


def test_reject_unexpected_baseline_fields_and_missing_answer(archive):
    path, request, evidence, _ = archive
    data = evidence.model_dump(mode="json")
    _reject(path, request, data | {"points": [], "requires_review": True})
    del data["answer"]
    _reject(path, request, data)


def test_recomputed_digest_cannot_authorize_a_shifted_anchor_or_nonlocal_lemma(archive):
    path, request, evidence, _ = archive
    data = evidence.model_dump(mode="json")
    data["anchors"][0] = {"start": 0, "end": len(request.reading_material)}
    _reject(path, request, data)
    data = evidence.model_dump(mode="json")
    data["question"]["tokens"][0]["lemma"] = 10**6
    _reject(path, request, data)


@pytest.mark.parametrize("field", ["actor", "objects", "counts", "links", "negated"])
def test_event_roles_must_be_derived_from_the_archived_arcs(archive, field):
    path, request, evidence, _ = archive
    data = evidence.model_dump(mode="json")
    event = data["source"]["events"][0]
    predicate = event["predicate"]
    event[field] = {
        "actor": predicate,
        "objects": [predicate],
        "counts": [[predicate, predicate]],
        "links": [[None, predicate]],
        "negated": not event["negated"],
    }[field]
    _reject(path, request, data)


@pytest.mark.parametrize("part", ["question", "source", "answer"])
@pytest.mark.parametrize("fault", ["empty", "past_end", "overlap", "bad_head", "raw_lemma"])
def test_each_document_has_its_own_offsets_indices_and_local_lemmas(archive, part, fault):
    path, request, evidence, _ = archive
    data = evidence.model_dump(mode="json")
    words = data[part]["tokens"]
    if fault == "empty":
        words[0]["end"] = words[0]["start"]
    elif fault == "past_end":
        field = {"question": "prompt", "source": "reading_material", "answer": "text"}[part]
        words[-1]["end"] = len(getattr(request, field)) + 1
    elif fault == "overlap":
        words[1]["start"] = words[0]["start"]
    elif fault == "bad_head":
        words[0]["head"] = len(words)
    else:
        words[0]["lemma"] = "plaintext"
    _reject(path, request, data)


@pytest.mark.parametrize("cross_sentence", [True, False], ids=["cross-sentence", "cycle"])
def test_dependency_tree_cannot_cross_sentence_or_form_a_detached_cycle(archive, cross_sentence):
    path, request, evidence, _ = archive
    data = evidence.model_dump(mode="json")
    tokens = data["source"]["tokens"]
    first = tokens[0]["sentence"]
    a, b, *_ = (i for i, t in enumerate(tokens) if t["sentence"] == first and t["head"] != i)
    if cross_sentence:
        tokens[a]["head"] = next(i for i, t in enumerate(tokens) if t["sentence"] != first)
    else:
        # Keep the original root intact. A single-root count alone cannot detect this.
        tokens[a]["head"], tokens[b]["head"] = b, a
    _reject(path, request, data)


@pytest.mark.parametrize("key", ["schema_version", "head"])
def test_even_identical_duplicate_keys_are_invalid_at_any_depth(archive, key):
    path, request, _, _ = archive
    raw = path.read_bytes()
    pattern = rb'"' + key.encode() + rb'"\s*:\s*(?:"[^"]*"|\d+)'
    tampered, count = re.subn(pattern, rb"\g<0>,\g<0>", raw, count=1)
    assert count == 1 and json.loads(raw) == json.loads(tampered)
    _reject(path, request, tampered)


def test_opaque_indexes_cannot_turn_one_name_into_another(tmp_path):
    req, evidence = archived_request(1)
    payload = evidence.model_dump(mode="json")
    # Different proper names in the original actor and the answer.
    subject = payload["source"]["events"][0]["actor"]
    payload["answer"]["tokens"][0]["lemma"] = payload["source"]["tokens"][subject]["lemma"]
    _reject(tmp_path / "changed.json", req, payload)


def test_opt_in_capture_uses_one_parser_call_and_original_v2_shape():
    from test_reading_nli import Model, SIMILAR
    from test_semantic_review import Parser
    from edu_grader.contextual_reading import joint_review, joint_review_with_dependencies

    req, evidence = archived_request()

    class StoredParser:
        calls = 0

        def extract_with_dependencies(self, request):
            self.calls += 1
            return Parser().extract(request), evidence

    parser = StoredParser()
    old = joint_review(req, SIMILAR, Model(), Parser())
    fresh, sidecar = joint_review_with_dependencies(req, SIMILAR, Model(), parser)
    assert old.model_dump_json() == fresh.model_dump_json()
    assert parser.calls == 1 and sidecar == evidence
