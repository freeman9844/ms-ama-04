import dataclasses
import json
import logging
from unittest.mock import ANY

import httpx
import pytest
from pydantic import BaseModel, ConfigDict

from agents.runtime import (
    CONTAINER_TEMPLATE,
    AgentError,
    AgentSpec,
    FoundryAgents,
    GatewayBlocked,
    GatewayThrottled,
    THROTTLE_MARKERS,
    _has,
    _status_error,
)

BASE = "https://ais.example/api/projects/proj-lending"


class Out(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str


SPEC = AgentSpec(
    name="data-assembly",
    model="gpt-5.4-mini",
    instructions="지시문",
    tools=({"type": "function", "name": "fetch_source", "parameters": {"type": "object"}, "strict": True},),
    output_name="assembly_result",
    output_schema={
        "type": "object",
        "properties": {"status": {"type": "string"}},
        "required": ["status"],
        "additionalProperties": False,
    },
    output_model=Out,
)


def fc(call_id: str, name: str, args: dict) -> dict:
    return {"type": "function_call", "call_id": call_id, "name": name, "arguments": json.dumps(args)}


def tool_round(*calls: dict, tokens: int = 50) -> httpx.Response:
    return httpx.Response(200, json={"status": "completed", "output": list(calls), "usage": {"total_tokens": tokens}})


def done(obj, status: str = "completed", tokens: int = 100) -> httpx.Response:
    text = obj if isinstance(obj, str) else json.dumps(obj)
    message = {"type": "message", "content": [{"type": "output_text", "text": text}]}
    return httpx.Response(200, json={"status": status, "output": [message], "usage": {"total_tokens": tokens}})


class FakeFoundry:
    def __init__(self, *responses, container_status: int = 200, delete_status: int | None = None):
        self.responses = list(responses)
        self.requests: list[dict] = []
        self.calls: list[tuple[str, str, object]] = []
        self.container_status = container_status
        self.delete_status = delete_status
        self.deleted_containers: list[str] = []
        self.deleted_conversations: list[str] = []
        self.delete_response = httpx.Response(200, json={"id": "cntr", "object": "container.deleted", "deleted": True})

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, request.url.path.removeprefix("/api/projects/proj-lending"), body))
        self.requests.append(
            {
                "method": request.method,
                "path": request.url.path,
                "api_version": request.url.params.get("api-version"),
                "body": body,
                "auth": request.headers.get("authorization"),
            }
        )
        if request.url.path.endswith("/versions"):
            return httpx.Response(200, json={"name": SPEC.name, "version": "3"})
        if request.url.path.endswith("/conversations"):
            return httpx.Response(200, json={"id": "conv_1"})
        if request.url.path.endswith("/responses"):
            item = self.responses.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        if request.method == "POST" and request.url.path.endswith("/containers"):
            if self.container_status >= 400:
                return httpx.Response(self.container_status, json={"error": "boom"})
            return httpx.Response(200, json={"id": "cntr_pre", "status": "running"})
        if request.method == "DELETE":
            tail = request.url.path.rsplit("/", 1)[1]
            if "/containers/" in request.url.path:
                self.deleted_containers.append(tail)
            elif "/conversations/" in request.url.path:
                self.deleted_conversations.append(tail)
            if self.delete_status is not None:
                return httpx.Response(self.delete_status)
            if "/containers/" in request.url.path:
                return self.delete_response
            return httpx.Response(200, json={"deleted": True})
        return httpx.Response(404)

    def responses_bodies(self) -> list[dict]:
        return [r["body"] for r in self.requests if r["path"].endswith("/responses")]


def agents(fake: FakeFoundry) -> FoundryAgents:
    return FoundryAgents(BASE, lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(fake)), sleep=lambda _: None)


def test_definition_has_function_tools_and_strict_json_schema():
    d = SPEC.definition()
    assert d["kind"] == "prompt" and d["model"] == "gpt-5.4-mini"
    assert d["tools"][0]["name"] == "fetch_source"
    fmt = d["text"]["format"]
    assert fmt == {"type": "json_schema", "name": "assembly_result", "strict": True, "schema": SPEC.output_schema}


def test_run_executes_tool_calls_and_validates_output():
    fake = FakeFoundry(
        tool_round(fc("c1", "fetch_source", {"source": "profile"}), fc("c2", "fetch_source", {"source": "tax"})),
        done({"status": "complete"}),
    )
    seen = []
    run = agents(fake).run(SPEC, "신청 app-1", {"fetch_source": lambda a: seen.append(a) or {"ok": a["source"]}})

    assert seen == [{"source": "profile"}, {"source": "tax"}]
    assert run.output == Out(status="complete")
    assert (run.agent_name, run.agent_version, run.conversation_id) == ("data-assembly", "3", "conv_1")
    assert (run.rounds, run.total_tokens, len(run.tool_calls)) == (1, 150, 2)
    first, second = fake.responses_bodies()
    assert first["input"] == "신청 app-1"
    for body in (first, second):
        assert body["conversation"] == "conv_1"
        # 이 프로세스가 만든 버전에 고정한다(배포 중 다른 인스턴스가 만든 새 지시문으로 돌지 않게).
        assert body["agent_reference"] == {"type": "agent_reference", "name": "data-assembly", "version": "3"}
    assert [(o["type"], o["call_id"], json.loads(o["output"])) for o in second["input"]] == [
        ("function_call_output", "c1", {"ok": "profile"}),
        ("function_call_output", "c2", {"ok": "tax"}),
    ]
    assert {r["auth"] for r in fake.requests} == {"Bearer tok"}
    assert run.record()["tool_calls"] == [
        {"name": "fetch_source", "arguments": {"source": "profile"}, "error": None},
        {"name": "fetch_source", "arguments": {"source": "tax"}, "error": None},
    ]


def test_agent_version_is_ensured_once_per_process():
    fake = FakeFoundry(done({"status": "a"}), done({"status": "b"}))
    client = agents(fake)
    client.run(SPEC, "x", {})
    client.run(SPEC, "y", {})
    versions = [r for r in fake.requests if r["path"].endswith("/versions")]
    assert len(versions) == 1
    assert versions[0]["path"] == "/api/projects/proj-lending/agents/data-assembly/versions"
    assert versions[0]["api_version"] == "v1"
    assert versions[0]["body"] == {"definition": SPEC.definition()}


def test_unknown_tool_bad_arguments_and_handler_failure_are_reported_without_details():
    bad_args = {"type": "function_call", "call_id": "c3", "name": "fetch_source", "arguments": "{not json"}
    fake = FakeFoundry(
        tool_round(fc("c1", "delete_everything", {}), fc("c2", "fetch_source", {"source": "pg"}), bad_args),
        done({"status": "complete"}),
    )

    def boom(_args):
        raise ValueError("내부 경로 /secret")

    run = agents(fake).run(SPEC, "x", {"fetch_source": boom})
    outputs = [json.loads(o["output"]) for o in fake.responses_bodies()[1]["input"]]
    assert outputs == [{"error": "unknown_tool"}, {"error": "tool_failed"}, {"error": "invalid_arguments"}]
    assert "secret" not in json.dumps(fake.responses_bodies()[1])
    assert [c["error"] for c in run.record()["tool_calls"]] == ["unknown_tool", "tool_failed", "invalid_arguments"]


def test_round_limit_raises_with_conversation_id():
    loop = [tool_round(fc(f"c{i}", "fetch_source", {"source": "pg"})) for i in range(3)]
    with pytest.raises(AgentError) as err:
        agents(FakeFoundry(*loop)).run(SPEC, "x", {"fetch_source": lambda a: {}}, max_rounds=2)
    assert err.value.conversation_id == "conv_1"


@pytest.mark.parametrize(
    "final",
    [
        httpx.Response(500, json={"error": "boom"}),
        done("not json"),
        done({"status": 1}),
        done({"status": "complete"}, status="incomplete"),
    ],
)
def test_failures_raise_agent_error_with_conversation_id(final):
    with pytest.raises(AgentError) as err:
        agents(FakeFoundry(final)).run(SPEC, "x", {})
    assert err.value.conversation_id == "conv_1"


def test_connect_failure_after_retry_budget_keeps_conversation_id():
    # 기본 재시도 1회: 첫 시도와 재시도가 모두 연결 오류여야 소진 경로를 지난다.
    fake = FakeFoundry(httpx.ConnectError("down"), httpx.ConnectError("down"))
    with pytest.raises(AgentError) as err:
        agents(fake).run(SPEC, "x", {})
    assert str(err.value) == "POST /openai/v1/responses: ConnectError"
    assert err.value.conversation_id == "conv_1"
    assert fake.responses == []


def test_default_client_bounds_connect_timeout_but_keeps_read_timeout():
    t = FoundryAgents(BASE, lambda: "tok")._client.timeout
    assert (t.connect, t.read, t.write, t.pool) == (10.0, 120.0, 120.0, 120.0)
    t = FoundryAgents(BASE, lambda: "tok", timeout=30.0)._client.timeout
    assert (t.connect, t.read) == (10.0, 30.0)


def test_failure_before_conversation_has_no_conversation_id():
    def down(_request):
        raise httpx.ConnectError("down")

    client = FoundryAgents(
        BASE, lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(down)), sleep=lambda _: None
    )
    with pytest.raises(AgentError) as err:
        client.run(SPEC, "x", {})
    assert err.value.conversation_id is None


def ci(container_id: str) -> dict:
    return {"type": "code_interpreter_call", "id": "ci_1", "container_id": container_id, "code": "print(1)", "status": "completed"}


def test_run_records_code_interpreter_containers_across_rounds():
    first = httpx.Response(
        200,
        json={"status": "completed", "output": [ci("cntr_a"), fc("c1", "fetch_source", {})], "usage": {"total_tokens": 5}},
    )
    final = done({"status": "ok"})
    final_body = final.json()
    final_body["output"] = [ci("cntr_a"), ci("cntr_b"), *final_body["output"]]
    fake = FakeFoundry(first, httpx.Response(200, json=final_body))
    run = agents(fake).run(SPEC, "입력", {"fetch_source": lambda a: {"ok": True}})
    assert run.containers == ("cntr_a", "cntr_b")
    assert run.record()["containers"] == ["cntr_a", "cntr_b"]


def test_missing_interpreter_container_is_not_complete_enumeration():
    body = done({"status": "ok"}).json()
    body["output"] = [ci(""), ci("cntr_known"), *body["output"]]
    with pytest.raises(AgentError) as err:
        agents(FakeFoundry(httpx.Response(200, json=body))).run(SPEC, "input", {})
    assert err.value.conversation_id == "conv_1" and err.value.containers == ("cntr_known",)


@pytest.mark.parametrize("fields,known", [
    ({}, ()), ({"output": None}, ()), ({"output": []}, ()), ({"output": {}}, ()),
    ({"output": [None, ci("cntr_late")]}, ("cntr_late",)),
    ({"output": [{"untyped": True}, ci("cntr_late")]}, ("cntr_late",)),
    ({"output": [{"type": "message", "content": "invalid"}]}, ()),
    ({"output": [ci("cntr_late")]}, ("cntr_late",)),
])
def test_interpreter_requires_itemized_response_across_rounds(fields, known):
    enabled = dataclasses.replace(SPEC, tools=(*SPEC.tools, {"type": "code_interpreter"}))
    response = {"status": "completed", "output_text": '{"status":"ok"}', **fields}
    fake = FakeFoundry(tool_round(ci("cntr_early"), fc("f", "fetch_source", {})), httpx.Response(200, json=response))
    with pytest.raises(AgentError) as err:
        agents(fake).run(enabled, "input", {})
    assert err.value.conversation_id == "conv_1" and err.value.containers == ("cntr_early", *known)


def test_no_interpreter_accepts_text_only_result():
    response = httpx.Response(200, json={"status": "completed", "output_text": '{"status":"ok"}'})
    assert agents(FakeFoundry(response)).run(SPEC, "input", {}).output == Out(status="ok")


def cited_message(*annotations):
    message = done({"status": "ok"}).json()["output"][0]
    message["content"][0]["annotations"] = list(annotations)
    return message


def container_citation(cid):
    return {"type": "container_file_citation", "container_id": cid, "file_id": "file_1",
            "filename": "synthetic.csv", "start_index": 0, "end_index": 1}


@pytest.mark.parametrize("citation", [
    container_citation("cntr_citation_only"), container_citation(None), None, {"container_id": "cntr_untyped"},
])
def test_unaccounted_container_citation_keeps_entire_known_inventory(citation):
    spec = dataclasses.replace(SPEC, tools=(*SPEC.tools, {"type": "code_interpreter"}))
    first = tool_round(ci("cntr_first"), fc("f", "fetch_source", {}))
    final = tool_round(cited_message(citation, container_citation("cntr_extra")), ci("cntr_last"))
    with pytest.raises(AgentError) as err:
        agents(FakeFoundry(first, final)).run(spec, "input", {})
    expected = {"cntr_first", "cntr_extra", "cntr_last"}
    if isinstance(citation, dict) and citation.get("container_id"):
        expected.add(citation["container_id"])
    assert err.value.conversation_id == "conv_1" and set(err.value.containers) == expected


@pytest.mark.parametrize("wrong", [None, {}, "invalid", [None], [container_citation("")]])
def test_malformed_annotations_cannot_certify_interpreter_inventory(wrong):
    spec = dataclasses.replace(SPEC, tools=({"type": "code_interpreter"},))
    message = cited_message()
    message["content"][0]["annotations"] = wrong
    with pytest.raises(AgentError) as err:
        agents(FakeFoundry(tool_round(message, ci("cntr_after")))).run(spec, "input", {})
    assert err.value.containers == ("cntr_after",)


def test_malformed_citation_envelope_keeps_identifiable_target():
    spec = dataclasses.replace(SPEC, tools=({"type": "code_interpreter"},))
    message = {"type": "message", "content": {"type": "output_text",
               "annotations": container_citation("cntr_recoverable")}}
    with pytest.raises(AgentError) as err:
        agents(FakeFoundry(tool_round(message))).run(spec, "input", {})
    assert err.value.containers == ("cntr_recoverable",)


def test_container_citations_can_reference_prior_or_later_calls_in_itemized_output():
    spec = dataclasses.replace(SPEC, tools=(*SPEC.tools, {"type": "code_interpreter"}))
    first = tool_round(ci("cntr_first"), fc("f", "fetch_source", {}))
    final = tool_round(cited_message(container_citation("cntr_first"), container_citation("cntr_last"),
                                     {"type": "file_citation", "file_id": "file_1"}), ci("cntr_last"))
    run = agents(FakeFoundry(first, final)).run(spec, "input", {})
    assert run.containers == ("cntr_first", "cntr_last")


@pytest.mark.parametrize("status,extra", [
    ("incomplete", []),
    ("completed", [{"type": "message", "content": []}]),
    ("completed", [{"type": "message", "content": [{"type": "unknown"}]}]),
    ("completed", [{"type": "function_call", "call_id": "broken"}]),
])
def test_malformed_intermediate_inventory_cannot_be_repaired_by_later_output(status, extra):
    enabled = dataclasses.replace(SPEC, tools=(*SPEC.tools, {"type": "code_interpreter"}))
    response = {"status": status, "output": [*extra, ci("cntr_known"), fc("f", "fetch_source", {})]}
    fake = FakeFoundry(httpx.Response(200, json=response), done({"status": "ok"}))
    with pytest.raises(AgentError) as err:
        agents(fake).run(enabled, "input", {})
    assert err.value.containers == ("cntr_known",)
    assert len(fake.responses_bodies()) == 1


def test_agent_error_carries_containers_for_cleanup():
    body = done("not json").json()
    body["output"] = [ci("cntr_x"), *body["output"]]
    fake = FakeFoundry(httpx.Response(200, json=body))
    with pytest.raises(AgentError) as e:
        agents(fake).run(SPEC, "입력", {})
    assert e.value.containers == ("cntr_x",)
    assert e.value.conversation_id == "conv_1"


@pytest.mark.parametrize(
    "first",
    [
        httpx.Response(200, json={"status": "completed", "output": [ci("cntr_x"), {"type": "function_call", "name": "fetch_source"}]}),
        httpx.Response(200, content=b"<html>gateway</html>"),
    ],
    ids=["call_without_call_id", "non_json_body"],
)
def test_unexpected_errors_become_agent_error_with_ids(first):
    with pytest.raises(AgentError) as e:
        agents(FakeFoundry(first)).run(SPEC, "입력", {"fetch_source": lambda a: {}})
    assert e.value.conversation_id == "conv_1"
    assert e.value.containers == (("cntr_x",) if first.content.startswith(b"{") else ())


def test_run_without_code_interpreter_has_no_containers():
    run = agents(FakeFoundry(done({"status": "ok"}))).run(SPEC, "입력", {})
    assert run.containers == ()


def test_delete_container_calls_containers_api():
    fake = FakeFoundry()
    assert agents(fake).delete_container("cntr_a") is True
    (req,) = fake.requests
    assert (req["method"], req["path"], req["auth"]) == ("DELETE", "/api/projects/proj-lending/openai/v1/containers/cntr_a", "Bearer tok")


def test_delete_container_failure_returns_false():
    fake = FakeFoundry()
    fake.delete_response = httpx.Response(404, json={"error": {"code": "not_found"}})
    assert agents(fake).delete_container("cntr_a") is False


@pytest.mark.parametrize(("status", "expected"), [(404, False), (200, True), (403, None), (503, None), (None, None)])
def test_container_exists_only_confirms_absence_for_target_404(status, expected):
    requests = []

    def handler(request):
        requests.append((request.method, str(request.url)))
        if status is None:
            raise httpx.ConnectError("offline", request=request)
        return httpx.Response(status)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert FoundryAgents(BASE, lambda: "tok", client=client).container_exists("cntr_actual") is expected
    assert requests == [("GET", BASE + "/openai/v1/containers/cntr_actual")]


def container(cid: str, created_at: int, status: str = "running") -> dict:
    return {"id": cid, "object": "container", "created_at": created_at, "status": status}


def containers_api(*pages):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(dict(request.url.params))
        page = pages[len(seen) - 1]
        return page if isinstance(page, httpx.Response) else httpx.Response(200, json=page)

    return FoundryAgents(BASE, lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler))), seen


def test_list_containers_pages_newest_first_until_cutoff():
    client, seen = containers_api(
        {"data": [container("c3", 300), container("c2", 200, "expired")], "has_more": True, "last_id": "c2"},
        {"data": [container("c1", 150), container("c0", 50)], "has_more": True, "last_id": "c0"},
    )
    listed = client.list_containers(100)
    assert [(c["id"], c["status"]) for c in listed] == [("c3", "running"), ("c2", "expired"), ("c1", "running")]
    assert seen == [{"limit": "100", "order": "desc"}, {"limit": "100", "order": "desc", "after": "c2"}]


def test_list_containers_stops_when_no_more_pages():
    client, seen = containers_api({"data": [container("c1", 150)], "has_more": False, "last_id": "c1"})
    assert [c["id"] for c in client.list_containers(0)] == ["c1"]
    assert len(seen) == 1


@pytest.mark.parametrize("page", [
    httpx.Response(403, json={"error": {}}),
    {"data": "nope", "has_more": False},
    {"data": [{"id": "c1", "status": "running"}], "has_more": False},
    {"data": [container("c1", 150)], "has_more": True},
])
def test_list_containers_unknown_inventory_is_none(page):
    client, _ = containers_api(page)
    assert client.list_containers(0) is None


@pytest.mark.parametrize(("response", "expected"), [
    (httpx.Response(404), True),
    (httpx.Response(200, json=container("c1", 150, "expired")), True),
    (httpx.Response(200, json=container("c1", 150)), False),
    (httpx.Response(200, json={"id": "c1"}), None),
    (httpx.Response(500), None),
])
def test_container_gone_reads_the_container_itself(response, expected):
    client, seen = containers_api(response)
    assert client.container_gone("c1") is expected and len(seen) == 1


def conversations_api(status: int, *, get_status: int = 404):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        if request.method == "DELETE":
            return httpx.Response(status, json={"id": "conv_a", "deleted": True} if status == 200 else {"error": {}})
        return httpx.Response(get_status, json={"id": "conv_a"} if get_status == 200 else {"error": {}})

    client = FoundryAgents(BASE, lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    return client, seen


@pytest.mark.parametrize(("status", "outcome"), [(200, "deleted"), (404, "absent"), (500, "failed")])
def test_delete_conversation_outcomes(status, outcome):
    client, seen = conversations_api(status)
    assert client.delete_conversation("conv_a") == outcome
    assert seen == [("DELETE", "/api/projects/proj-lending/openai/v1/conversations/conv_a")]


def test_delete_conversation_network_error_is_failed():
    def down(request):
        raise httpx.ConnectError("down")

    client = FoundryAgents(
        BASE, lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(down)), sleep=lambda _: None
    )
    assert client.delete_conversation("conv_a") == "failed"
    assert client.conversation_exists("conv_a") is None


@pytest.mark.parametrize(("get_status", "exists"), [(200, True), (404, False), (500, None)])
def test_conversation_exists(get_status, exists):
    client, seen = conversations_api(200, get_status=get_status)
    assert client.conversation_exists("conv_a") is exists
    assert seen == [("GET", "/api/projects/proj-lending/openai/v1/conversations/conv_a")]

def usage_round(*calls: dict, inp: int, out: int) -> httpx.Response:
    usage = {"input_tokens": inp, "output_tokens": out, "total_tokens": inp + out}
    return httpx.Response(200, json={"status": "completed", "output": list(calls), "usage": usage})


def usage_done(obj, inp: int, out: int) -> httpx.Response:
    message = {"type": "message", "content": [{"type": "output_text", "text": json.dumps(obj)}]}
    usage = {"input_tokens": inp, "output_tokens": out, "total_tokens": inp + out}
    return httpx.Response(200, json={"status": "completed", "output": [message], "usage": usage})


def test_run_accumulates_input_output_tokens_and_model():
    fake = FakeFoundry(
        usage_round(fc("c1", "fetch_source", {"source": "profile"}), inp=40, out=10),
        usage_done({"status": "complete"}, inp=70, out=30),
    )
    run = agents(fake).run(SPEC, "신청", {"fetch_source": lambda a: {"ok": 1}})
    assert (run.input_tokens, run.output_tokens, run.total_tokens) == (110, 40, 150)
    assert run.model == "gpt-5.4-mini"
    assert "input_tokens" not in run.record()  # 감사 기록 형식은 그대로


def test_missing_usage_split_counts_zero():
    run = agents(FakeFoundry(done({"status": "complete"}, tokens=100))).run(SPEC, "신청", {})
    assert (run.input_tokens, run.output_tokens, run.total_tokens) == (0, 0, 100)


def _gateway_agents(responses, sleeps, **kw):
    def handle(request: httpx.Request) -> httpx.Response:
        if "/versions" in request.url.path:
            return httpx.Response(200, json={"version": "1"})
        if request.url.path.endswith("/conversations"):
            return httpx.Response(200, json={"id": "conv-1"})
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    client = httpx.Client(transport=httpx.MockTransport(handle))
    return FoundryAgents(BASE, lambda: "tok", client=client, sleep=sleeps.append, **kw)


def test_runtime_retries_429_once():
    sleeps = []
    a = _gateway_agents([httpx.Response(429, headers={"retry-after": "2"}), httpx.Response(200, json={"ok": 1})], sleeps)
    assert a._call("POST", "/openai/v1/responses", {}) == {"ok": 1}
    assert sleeps == [2.0]


def test_runtime_without_throttle_retry_raises_on_first_429():
    sleeps = []
    responses = [httpx.Response(429, headers={"retry-after": "2"}), httpx.Response(200, json={"ok": 1})]
    a = _gateway_agents(responses, sleeps, retry_throttle=False)
    with pytest.raises(GatewayThrottled):
        a._call("POST", "/openai/v1/responses", {})
    assert sleeps == [] and len(responses) == 1


def test_runtime_second_429_raises_throttled_without_body():
    sleeps = []
    body = {"error": {"message": "secret-ish detail"}}
    a = _gateway_agents([httpx.Response(429, json=body), httpx.Response(429, json=body)], sleeps)
    with pytest.raises(GatewayThrottled) as info:
        a._call("POST", "/openai/v1/responses", {}, "conv-9")
    assert str(info.value) == "rate_limited: POST /openai/v1/responses"
    assert info.value.conversation_id == "conv-9"
    assert sleeps == [1.0]


@pytest.mark.parametrize("header, expected", [("120", 10.0), ("abc", 1.0), ("-3", 1.0), ("nan", 1.0)])
def test_retry_after_is_clamped(header, expected):
    sleeps = []
    a = _gateway_agents([httpx.Response(429, headers={"retry-after": header}), httpx.Response(200, json={})], sleeps)
    a._call("POST", "/x", {})
    assert sleeps == [expected]


def test_spec_throttle_retries_back_off_exponentially_then_raise():
    sleeps = []
    responses = [httpx.Response(429) for _ in range(6)]
    a = _gateway_agents(responses, sleeps)
    spec = dataclasses.replace(SPEC, throttle_retries=5)
    with pytest.raises(GatewayThrottled):
        a.run(spec, "신청", {})
    assert sleeps == [1.0, 2.0, 4.0, 8.0, 16.0] and responses == []


def test_backoff_honours_longer_retry_after_and_caps_at_max():
    sleeps = []
    responses = [httpx.Response(429, headers={"retry-after": "9"}), httpx.Response(429), httpx.Response(429),
                 httpx.Response(429), httpx.Response(429), httpx.Response(429), done({"status": "ok"})]
    a = _gateway_agents(responses, sleeps)
    assert a._call("POST", "/openai/v1/responses", {}, throttle_retries=6)["status"] == "completed"
    assert sleeps == [9.0, 2.0, 4.0, 8.0, 16.0, 30.0]


def test_spec_throttle_retries_recover_after_three_429s():
    sleeps = []
    responses = [httpx.Response(429), httpx.Response(429), httpx.Response(429), done({"status": "ok"})]
    a = _gateway_agents(responses, sleeps)
    run = a.run(dataclasses.replace(SPEC, throttle_retries=5), "신청", {})
    assert run.output.status == "ok"
    assert sleeps == [1.0, 2.0, 4.0]


def test_connect_timeout_is_retried_with_backoff():
    sleeps = []
    responses = [httpx.ConnectTimeout("t"), done({"status": "ok"})]
    a = _gateway_agents(responses, sleeps)
    assert a._call("POST", "/openai/v1/responses", {}, throttle_retries=3)["status"] == "completed"
    assert sleeps == [1.0] and responses == []


def test_connect_error_exhausts_shared_budget_then_raises_agent_error():
    sleeps = []
    responses = [httpx.Response(429), httpx.ConnectError("c"), httpx.ConnectError("c"), done({"status": "ok"})]
    a = _gateway_agents(responses, sleeps)
    with pytest.raises(AgentError) as info:
        a._call("POST", "/openai/v1/responses", {}, "conv-1", throttle_retries=2)
    assert str(info.value) == "POST /openai/v1/responses: ConnectError"
    assert info.value.conversation_id == "conv-1"
    assert sleeps == [1.0, 2.0] and len(responses) == 1


@pytest.mark.parametrize("error", [httpx.ReadTimeout("r"), httpx.RemoteProtocolError("p")])
def test_errors_after_request_may_have_reached_server_are_not_retried(error):
    sleeps = []
    responses = [error, done({"status": "ok"})]
    a = _gateway_agents(responses, sleeps)
    with pytest.raises(AgentError):
        a._call("POST", "/openai/v1/responses", {}, throttle_retries=3)
    assert sleeps == [] and len(responses) == 1


def test_424_is_not_retried():
    sleeps = []
    responses = [httpx.Response(424, json={"error": {"message": "RequestTimedOut"}}), done({"status": "ok"})]
    a = _gateway_agents(responses, sleeps)
    with pytest.raises(AgentError):
        a._call("POST", "/openai/v1/responses", {}, throttle_retries=3)
    assert sleeps == [] and len(responses) == 1


def test_probe_mode_does_not_retry_connect_errors():
    sleeps = []
    responses = [httpx.ConnectTimeout("t"), done({"status": "ok"})]
    a = _gateway_agents(responses, sleeps, retry_throttle=False)
    with pytest.raises(AgentError):
        a._call("POST", "/openai/v1/responses", {}, throttle_retries=3)
    assert sleeps == [] and len(responses) == 1


def test_context_length_400_is_not_throttled():
    sleeps = []
    body = {
        "error": {
            "code": "context_length_exceeded",
            "message": "This model's maximum context length is 128000 tokens. Please reduce the token limit of your messages.",
        }
    }
    a = _gateway_agents([httpx.Response(400, json=body)], sleeps)
    with pytest.raises(AgentError) as info:
        a._call("POST", "/openai/v1/responses", {})
    assert type(info.value) is AgentError
    assert "HTTP 400" in str(info.value)
    assert sleeps == []


def test_gate2_throttle_body_matches_throttle_markers():
    # Task 4 관문 2 실측 본문(HTTP 429). 상태와 별개로 표지어도 걸려야 한다.
    body = {
        "error": {
            "code": "rate_limit_exceeded",
            "message": "Rate limit exceeded. Model could not be accessed - Received 429 status code from model. "
            "ModelGateway response: {'statusCode': 429, 'message': 'Token limit is exceeded. Try again in 53 seconds.'} "
            "Request ID: req-2.",
            "type": "error",
            "additionalInfo": {"request_id": "req-2", "rate_limit_source": "unknown"},
        }
    }
    assert _has(json.dumps(body), THROTTLE_MARKERS)


# Task 4 관문 3 실측: Agent Service가 APIM llm-content-safety의 403을 424 CustomerManagedDownstreamError로 감싸 돌려준다.
GATE3_424_BODY = {
    "error": {
        "message": "CustomerManagedDownstreamError ModelGateway response: {'error': 'CustomerManagedDownstreamError', "
        "'message': 'Data proxy returned 424 because the customer-managed downstream service responded with 403. "
        "This indicates a customer-managed downstream issue rather than a data proxy failure.', "
        "'innerStatusCode': 403, 'innerReasonPhrase': 'Forbidden'} Request ID: req-1",
        "type": "server_error",
        "param": None,
        "code": "model_error",
        "request_id": "req-1",
    }
}


@pytest.mark.parametrize(
    "status, body",
    [
        (403, {"error": {"code": "ContentSafety", "message": "Prompt Shield detected jailbreak in 사용자 입력"}}),
        (424, GATE3_424_BODY),
    ],
)
def test_runtime_block_marker_raises_blocked_without_body(status, body):
    sleeps = []
    a = _gateway_agents([httpx.Response(status, json=body)], sleeps)
    with pytest.raises(GatewayBlocked) as info:
        a._call("POST", "/openai/v1/responses", {})
    assert str(info.value) == "content_blocked: POST /openai/v1/responses"
    assert sleeps == []


def test_status_error_classifies_failed_responses():
    blocked = _status_error({"status": "failed", "error": {"code": "content_filter"}}, "c1")
    throttled = _status_error({"status": "failed", "error": {"code": "rate_limit_exceeded"}}, "c1")
    other = _status_error({"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}}, "c1")
    assert type(blocked) is GatewayBlocked and str(blocked) == "content_blocked: 응답 상태 failed"
    assert type(throttled) is GatewayThrottled and str(throttled) == "rate_limited: 응답 상태 failed"
    assert type(other) is AgentError and str(other) == "응답 상태 incomplete"


def test_run_preserves_gateway_error_type():
    a = _gateway_agents([httpx.Response(403, json={"error": {"code": "ContentSafety"}})], [])
    with pytest.raises(GatewayBlocked) as info:
        a.run(SPEC, "입력", {})
    assert info.value.conversation_id == "conv-1"


TEMPLATED = dataclasses.replace(SPEC, tools=({"type": "code_interpreter", "container": CONTAINER_TEMPLATE},))


def test_definition_declares_container_input_only_for_template():
    assert TEMPLATED.definition()["structured_inputs"] == {
        "container_id": {"description": ANY, "required": True, "schema": {"type": "string"}}
    }
    plain = dataclasses.replace(SPEC, tools=({"type": "code_interpreter"},))
    assert "structured_inputs" not in plain.definition()
    assert "structured_inputs" not in SPEC.definition()


def test_templated_run_creates_container_registers_then_responds():
    fake = FakeFoundry(tool_round(fc("f", "fetch_source", {})), done({"status": "ok"}))
    seen = []
    run = agents(fake).run(
        TEMPLATED, "hi", {"fetch_source": lambda a: {}},
        register=lambda c, ids: seen.append((c, ids, len(fake.responses_bodies()))),
    )
    assert seen == [("conv_1", ["cntr_pre"], 0)]  # 등록 시점에 /responses 호출 0회
    posts = [p for m, p, _ in fake.calls if m == "POST"]
    assert posts[1:3] == ["/openai/v1/conversations", "/openai/v1/containers"]
    create = next(b for m, p, b in fake.calls if p == "/openai/v1/containers")
    assert create == {"name": "data-assembly", "expires_after": {"anchor": "last_active_at", "minutes": 20}}
    bodies = fake.responses_bodies()
    assert len(bodies) == 2 and all(b["structured_inputs"] == {"container_id": "cntr_pre"} for b in bodies)
    assert run.containers == ("cntr_pre",)


class Boom(Exception):
    pass


def _raise_boom(_conversation_id, _container_ids):
    raise Boom("등록 실패")


@pytest.mark.parametrize("delete_status", [None, 500])
def test_register_failure_deletes_empty_targets_and_reraises_unwrapped(delete_status):
    fake = FakeFoundry(delete_status=delete_status)
    with pytest.raises(Boom):
        agents(fake).run(TEMPLATED, "hi", {}, register=_raise_boom)
    # 정리 삭제가 실패해도(500) 시도는 하고, 원래 등록 예외가 그대로 올라간다.
    assert fake.responses_bodies() == []
    assert fake.deleted_containers == ["cntr_pre"] and fake.deleted_conversations == ["conv_1"]


def test_container_create_failure_never_registers_or_responds():
    fake = FakeFoundry(container_status=500)
    seen = []
    with pytest.raises(AgentError) as e:
        agents(fake).run(TEMPLATED, "hi", {}, register=lambda c, ids: seen.append(c))
    assert e.value.conversation_id == "conv_1" and e.value.containers == ()
    assert seen == [] and fake.responses_bodies() == []


def test_foreign_container_in_output_is_tracked_and_warned(caplog):
    body = done({"status": "ok"}).json()
    body["output"] = [ci("cntr_other"), *body["output"]]
    fake = FakeFoundry(httpx.Response(200, json=body))
    with caplog.at_level(logging.WARNING, logger="agents.runtime"):
        run = agents(fake).run(TEMPLATED, "hi", {}, register=lambda c, ids: None)
    assert run.containers == ("cntr_pre", "cntr_other")
    assert [r.getMessage() for r in caplog.records] == ["unexpected_container"]


def test_untemplated_spec_creates_no_container_and_sends_no_structured_inputs():
    fake = FakeFoundry(done({"status": "ok"}))
    seen = []
    agents(fake).run(SPEC, "hi", {}, register=lambda c, ids: seen.append((c, ids)))
    assert not any(p == "/openai/v1/containers" for _, p, _ in fake.calls)
    assert all("structured_inputs" not in b for b in fake.responses_bodies())
    assert seen == [("conv_1", [])]