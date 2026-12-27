"""No model, server, credentials or archived questions are needed."""

import asyncio
from hashlib import sha256
import json
from pathlib import Path

import httpx
import pytest


@pytest.fixture
def local(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import capture_event_qwen

    monkeypatch.setattr(capture_event_qwen, "MODEL", sha256(b"test").hexdigest())
    (tmp_path / "weights").write_bytes(b"test")
    return capture_event_qwen


@pytest.fixture
def pairs(local):
    import capture_event_pairs

    return capture_event_pairs


def reply(data, *, stop="stop", refusal=None):
    message = {"content": json.dumps(data), "refusal": refusal}
    return {"choices": [{"message": message, "finish_reason": stop}]}


def test_question_conditioning_keeps_source_answer_and_gold_separate(pairs):
    row = dict(
        question="How many?",
        answer="STUDENT",
        material="PASSAGE",
        expected=["REFERENCE"],
        id="IDENTITY",
        kind="KIND",
        official_points=[
            dict(subject="Jan", evidence="SECRET", semantic={"score": 0}),
            dict(subject="Fran", evidence="GOLD"),
        ],
    )
    data = pairs.inputs([(row, {"expected": "LABEL"}), (row, {})])
    altered = row | {"id": "unrelated", "expected": [], "kind": "DIFFERENT"}
    assert pairs.inputs([(altered, {})]) == data
    texts = json.loads(data)
    assert len(texts) == 2
    assert {json.loads(s)["document"] for s in texts} == {"STUDENT", "PASSAGE"}
    for text in texts:
        body = pairs.payload(text)
        assert json.loads(body["messages"][1]["content"]) == {
            "question": row["question"],
            "slots": ["Jan", "Fran"],
            "document": json.loads(text)["document"],
        }
        schema = body["response_format"]["json_schema"]["schema"]
        events = schema["properties"]["events"]
        assert events["minItems"] == events["maxItems"] == 2
        assert events["items"]["minItems"] == events["items"]["maxItems"] == 6
    assert pairs.inputs([(row | dict(answer="new answer"), {})]) != data


@pytest.mark.parametrize(
    "invalid",
    [
        reply({"events": [], "links": []}, stop="length"),
        reply({"events": [], "links": []}, refusal="unavailable"),
        reply({"events": [], "links": [], "grade": 1}),
        reply({"events": [["one"]], "links": []}),
        reply({"events": [["A", "did", 3, "items", ""]], "links": []}),
        reply({"events": [], "links": [["one"]]}),
        reply({"events": [], "links": [["x", "y"]] * 7}),
        {"choices": []},
    ],
)
def test_reject_invalid_event_responses(local, invalid):
    with pytest.raises(ValueError):
        local.decode(invalid)


@pytest.mark.parametrize(
    "invalid",
    [
        reply({"events": [["x"] * 5]}),
        reply({"events": [[1] * 6]}),
        reply({"events": [], "links": []}),
        reply({"events": "invalid"}),
        reply({"events": []}, stop="length"),
        reply({"events": []}, refusal="refused"),
    ],
)
def test_reject_invalid_pair_responses(pairs, invalid):
    with pytest.raises(ValueError):
        pairs.decode(invalid)


def capture(local, folder, texts, port=18200, **kwargs):
    src = folder / "texts"
    data = json.dumps(texts).encode()
    src.write_bytes(data)
    kwargs.setdefault("digest", sha256(data).hexdigest())
    target = folder / "output.json"
    asyncio.run(local.capture(src, target, port, folder / "weights", **kwargs))
    return json.loads(target.read_bytes())


@pytest.mark.parametrize(
    "check", ["low", "high", "weights", "digest", "output", "rows"]
)
def test_refuse_invalid_runs_before_network(local, monkeypatch, tmp_path, check):
    def forbidden(**kwargs):
        pytest.fail("Client must not be opened")

    monkeypatch.setattr(local.httpx, "AsyncClient", forbidden)
    port = {"low": 1023, "high": 65536}.get(check, 18200)
    options = {"digest": "bad"} if check == "digest" else {}
    if check == "weights":
        (tmp_path / "weights").write_bytes(b"wrong")
    if check in {"output", "rows"}:
        old = tmp_path / ("output.json" if check == "output" else "output.rows")
        old.write_bytes(b"existing")
    expected = FileExistsError if check in {"output", "rows"} else ValueError
    with pytest.raises(expected):
        capture(local, tmp_path, ["hello"], port, **options)
    if expected is FileExistsError:
        assert old.read_bytes() == b"existing"


def mock_server(monkeypatch, responder):
    original = httpx.AsyncClient

    def client(**kwargs):
        assert kwargs["base_url"] == "http://127.0.0.1:18200"
        assert kwargs["trust_env"] is kwargs["follow_redirects"] is False
        return original(transport=httpx.MockTransport(responder), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)


def test_wrong_alias_blocks_all_text_requests(local, monkeypatch, tmp_path):
    def serve(request):
        assert request.url.path == "/v1/models"
        return httpx.Response(200, json={"data": [{"id": local.ALIAS}, {"id": "x"}]})

    mock_server(monkeypatch, serve)
    with pytest.raises(ValueError, match="alias"):
        capture(local, tmp_path, ["test"])
    assert not (tmp_path / "output.json").exists()


@pytest.mark.parametrize("texts", [[], [" "], ["x", "x"], [{"text": "x", "gold": []}]])
def test_even_matching_digest_cannot_authorize_labelled_input(
    local, monkeypatch, tmp_path, texts
):
    def forbidden(**kwargs):
        pytest.fail("Client must not be opened")

    monkeypatch.setattr(local.httpx, "AsyncClient", forbidden)
    with pytest.raises(ValueError):
        capture(local, tmp_path, texts)
    assert not (tmp_path / "output.rows").exists()


@pytest.mark.parametrize("count", [0, 1, 2, 3])
def test_per_request_pair_cardinality_and_document_isolation(
    local, pairs, monkeypatch, tmp_path, count
):
    row = dict(
        question="Q",
        material="SOURCE Ada packed 3 boxes and Mira packed 6 boxes.",
        answer="ANSWER Mira packed 6 boxes. Ada packed 3 boxes.",
        official_points=[
            {"subject": "Ada", "semantic": "GOLD"},
            {"subject": "Mira", "semantic": "LABEL"},
        ],
    )
    texts = json.loads(pairs.inputs([(row, {})]))
    candidates = [
        ["Ada", "3 boxes", "count", "box", "", "3"],
        ["Mira", "6 boxes", "count", "box", "", "6"],
        ["", "", "unknown", "", "", ""],
    ]
    calls = []

    def serve(request):
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": local.ALIAS}]})
        data = json.loads(request.content)
        system, user = data["messages"]
        assert system == {"role": "system", "content": pairs.PROMPT}
        assert user["role"] == "user"
        fields = json.loads(user["content"])
        document = fields["document"]
        calls.append(document)
        assert fields == dict(question="Q", slots=["Ada", "Mira"], document=document)
        assert ("SOURCE" in user["content"]) != ("ANSWER" in user["content"])
        return httpx.Response(200, json=reply({"events": candidates[:count]}))

    mock_server(monkeypatch, serve)
    result = capture(local, tmp_path, texts, build=pairs.payload, parse=pairs.decode)
    assert sorted(calls) == [row["answer"], row["material"]]
    assert len(result["rows"]) == 2
    for saved in result["rows"]:
        assert saved["status"] == ("ok" if count == 2 else "invalid")
        assert saved["events"] == (candidates[:2] if count == 2 else [])


def test_failed_requests_stay_in_original_order(local, monkeypatch, tmp_path):
    texts = ["ok", "timeout", "invalid", "oversize", "redirect", "bad JSON"]

    async def serve(request):
        assert request.url.host == "127.0.0.1"
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": local.ALIAS}]})
        assert request.url.path == "/v1/chat/completions"
        data = json.loads(request.content)
        msg = json.loads(data["messages"][1]["content"])
        assert set(msg) == {"text"}
        value = msg["text"]
        assert data["messages"][0]["content"] == local.PROMPT
        if value == "timeout":
            raise httpx.ReadTimeout("mock", request=request)
        if value == "redirect":
            return httpx.Response(307, headers={"Location": "https://example.invalid/"})
        if value == "oversize":
            return httpx.Response(
                200,
                content=b" " * 32769
                + json.dumps(reply({"events": [], "links": []})).encode(),
            )
        if value == "bad JSON":
            return httpx.Response(200, content=b"{")
        await asyncio.sleep(0)
        doc = {"events": [], "links": []} if value == "ok" else {"grade": 1}
        return httpx.Response(200, json=reply(doc))

    mock_server(monkeypatch, serve)
    result = capture(local, tmp_path, texts)
    assert result["revision"] == local.MODEL
    assert (
        result["input_sha256"] == sha256((tmp_path / "texts").read_bytes()).hexdigest()
    )
    rows = result["rows"]
    assert [r["text"] for r in rows] == texts
    assert [r["status"] for r in rows] == ["ok", "timeout"] + ["invalid"] * 4
    assert all(r["events"] == r["links"] == [] for r in rows)
    for i, row in enumerate(rows):
        assert (
            json.loads((tmp_path / "output.rows" / f"{i:03}.json").read_bytes()) == row
        )
