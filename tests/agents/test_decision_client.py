import json

import httpx
import pytest

from agents.txn_classify import CRITERIA, DecisionClient, DecisionError


def decision_client(handler, sleeps=None):
    return DecisionClient(
        "https://ais.example/", "decision-1", lambda: "tok",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        sleep=(sleeps.append if sleeps is not None else lambda _s: None),
    )


def _ok():
    return httpx.Response(200, json={"answers": {"category": {"choice": "supplier", "confidence": 0.9}}})


def test_decision_client_request_and_parse():
    seen = {}

    def handler(request):
        seen["url"], seen["auth"] = str(request.url), request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        answer = {"type": "choice", "choice": "supplier", "confidence": 0.94, "probabilities": {}}
        return httpx.Response(200, json={"answers": {"category": answer}})

    state = {"business_industry": "카페", "direction": "outflow", "transaction_type": "TRANSFER_OUT", "description": "x"}
    assert decision_client(handler).choose(state) == ("supplier", 0.94)
    assert seen["url"] == "https://ais.example/providers/microsoft/v1/systemone"
    assert seen["auth"] == "Bearer tok"
    body = seen["body"]
    assert body["model"] == "decision-1" and body["state"] == state
    question = body["questions"]["category"]
    assert question["type"] == "choice" and question["criteria"] == CRITERIA


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(429, json={"error": "busy"}),
        httpx.Response(200, json={"answers": {}}),
        httpx.Response(200, json={"answers": {"category": {"choice": "casino", "confidence": 0.9}}}),
        httpx.Response(200, json={"answers": {"category": {"choice": "supplier", "confidence": "high"}}}),
    ],
)
def test_decision_client_errors(response):
    with pytest.raises(DecisionError):
        decision_client(lambda _r: response).choose({"description": "x"})


@pytest.mark.parametrize("confidence", ["NaN", "Infinity", "1.5", "-0.1", "true"])
def test_decision_client_rejects_non_probability_confidence(confidence):
    raw = '{"answers": {"category": {"choice": "supplier", "confidence": %s}}}' % confidence
    response = httpx.Response(200, content=raw.encode(), headers={"content-type": "application/json"})
    with pytest.raises(DecisionError):
        decision_client(lambda _r: response).choose({"description": "x"})


@pytest.mark.parametrize("confidence", [0, 1])
def test_decision_client_accepts_probability_bounds(confidence):
    response = httpx.Response(200, json={"answers": {"category": {"choice": "supplier", "confidence": confidence}}})
    assert decision_client(lambda _r: response).choose({"description": "x"}) == ("supplier", float(confidence))


def test_decision_client_network_error():
    def down(_request):
        raise httpx.ConnectError("down")

    with pytest.raises(DecisionError):
        decision_client(down).choose({"description": "x"})


def test_decision_client_retries_throttle_and_gateway_errors_then_succeeds():
    replies, sleeps = [httpx.Response(429), httpx.Response(503), httpx.Response(504), _ok()], []
    client = decision_client(lambda _r: replies.pop(0), sleeps)
    assert client.choose({"description": "x"}) == ("supplier", 0.9)
    assert replies == [] and sleeps == [2.0, 4.0, 8.0]


def test_decision_client_gives_up_after_three_retries():
    calls = []

    def busy(request):
        calls.append(request)
        return httpx.Response(429)

    with pytest.raises(DecisionError, match="HTTP 429"):
        decision_client(busy).choose({"description": "x"})
    assert len(calls) == 4


def test_decision_client_does_not_retry_other_errors():
    calls = []

    def bad(request):
        calls.append(request)
        return httpx.Response(400, json={"error": "bad"})

    with pytest.raises(DecisionError):
        decision_client(bad).choose({"description": "x"})
    assert len(calls) == 1


def test_decision_client_retries_zero_leaves_retry_to_transport():
    calls = []

    def busy(request):
        calls.append(request)
        return httpx.Response(429)

    client = DecisionClient(
        "https://ais.example/", "decision-1", lambda: "tok",
        client=httpx.Client(transport=httpx.MockTransport(busy)), retries=0,
    )
    with pytest.raises(DecisionError):
        client.choose({"description": "x"})
    assert len(calls) == 1
