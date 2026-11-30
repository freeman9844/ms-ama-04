import json

import httpx
import pytest

from agents.txn_classify import CRITERIA, DecisionClient, DecisionError


def decision_client(handler):
    return DecisionClient(
        "https://ais.example/", "decision-1", lambda: "tok",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )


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


def test_decision_client_network_error():
    def down(_request):
        raise httpx.ConnectError("down")

    with pytest.raises(DecisionError):
        decision_client(down).choose({"description": "x"})
