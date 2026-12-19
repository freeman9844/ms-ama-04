"""Foundry 프롬프트 에이전트 런타임(function tool 루프 + 구조화 출력).

probe(2026-10-31)로 확인한 REST 형태만 쓴다.
- 버전 생성: POST {project}/agents/{name}/versions?api-version=v1 (같은 정의면 같은 버전)
- 대화 생성: POST {project}/openai/v1/conversations
- 응답 생성: POST {project}/openai/v1/responses (agent_reference(이름 + 이 프로세스가 만든 버전) + conversation)
도구는 이 프로세스 안에서 실행하고, 도구 예외 내용은 모델에 보내지 않는다.
"""

import hashlib
import json
import logging
import math
import time
from collections.abc import Callable, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from agents.sandbox import is_sandbox_target

AGENTS_API_VERSION = "v1"
ToolHandler = Callable[[dict[str, Any]], dict[str, Any]]
Register = Callable[[str, list[str]], None]
# 사전 생성한 Code Interpreter 컨테이너를 에이전트 정의의 템플릿 자리에 끼우는 구조화 입력 이름.
CONTAINER_INPUT = "container_id"
CONTAINER_TEMPLATE = "{{container_id}}"
CONTAINER_EXPIRES_AFTER = {"anchor": "last_active_at", "minutes": 20}
# ANALYST_CODE_RUNTIME=sandbox의 함수 도구 이름. 이 도구가 있으면 컨테이너 대신 Sandbox를 연다.
RUN_PYTHON = "run_python"

log = logging.getLogger(__name__)


class AgentError(RuntimeError):
    def __init__(
        self, message: str, conversation_id: str | None = None, containers: tuple[str, ...] = ()
    ) -> None:
        super().__init__(message)
        self.conversation_id = conversation_id
        self.containers = containers
        self.input_tokens = 0
        self.output_tokens = 0


MAX_RETRY_AFTER_S = 10.0
DEFAULT_RETRY_AFTER_S = 1.0
# 429 지수 백오프: n번째(0부터) 재시도 전 max(retry-after, 1·2^n)초를 기다리고 상한은 30초다(5회면 최소 1·2·4·8·16초).
BACKOFF_BASE_S = 1.0
MAX_BACKOFF_S = 30.0
# 연결 수립 제한. 기본 클라이언트의 읽기·쓰기 제한(120초)을 연결에도 쓰면 연결 재시도 한 번이 2분이 된다.
CONNECT_TIMEOUT_S = 10.0
# 연결 단계 오류(ConnectError·ConnectTimeout)는 요청이 서버에 도달하지 않았으므로 다시 보내도 입력이 중복되지 않는다.
# 429와 같은 재시도 횟수(throttle_retries)를 나눠 쓰고 대기는 1·2^n초(상한 30초)다.
# 소문자 부분 문자열. AI 게이트웨이(APIM llm-content-safety·llm-token-limit)와 모델 자체 필터의 오류 본문을 가른다.
# Task 4 관문에서 관측한 본문에 맞춰 보정한다. 한도 표지어는 관측 문구 그대로 좁혀
# 다른 400(예: 컨텍스트 길이 초과의 "token limit")을 한도로 오인하지 않게 한다.
# "'innerstatuscode': 403": Agent Service가 APIM llm-content-safety의 403을 HTTP 424 CustomerManagedDownstreamError로
# 감싸 돌려준다(Task 4 관문 3). openai API에서 내부 403은 이 정책뿐이다(키 오류는 401).
BLOCK_MARKERS = (
    "content_filter", "content safety", "contentsafety", "responsibleaipolicyviolation", "jailbreak", "prompt shield",
    "'innerstatuscode': 403",
)
THROTTLE_MARKERS = (
    "rate_limit", "rate limit exceeded", "ratelimit", "too many requests", "token limit is exceeded", "tokens per minute",
)


class GatewayBlocked(AgentError):
    """콘텐츠 안전 정책이 요청·응답을 막았다. 메시지는 'content_blocked:'로 시작하고 본문을 담지 않는다."""


class GatewayThrottled(AgentError):
    """게이트웨이 토큰 한도(429)에 걸렸다. 메시지는 'rate_limited:'로 시작한다."""


def _has(text: str, markers: tuple[str, ...]) -> bool:
    low = text.lower()
    return any(m in low for m in markers)


def _retry_after(response: httpx.Response) -> float:
    try:
        value = float(response.headers.get("retry-after", DEFAULT_RETRY_AFTER_S))
    except ValueError:
        value = DEFAULT_RETRY_AFTER_S
    if not math.isfinite(value):
        value = DEFAULT_RETRY_AFTER_S
    return min(max(value, 0.0), MAX_RETRY_AFTER_S)


def _backoff(response: httpx.Response, attempt: int) -> float:
    return min(max(_retry_after(response), BACKOFF_BASE_S * 2**attempt), MAX_BACKOFF_S)


def _status_error(response: dict[str, Any], conversation_id: str | None) -> AgentError:
    """completed가 아닌 응답을 오류로. 차단·한도를 구분하고 본문은 메시지에 넣지 않는다."""
    status = response.get("status")
    detail = json.dumps({k: response.get(k) for k in ("error", "incomplete_details")}, ensure_ascii=False)
    if _has(detail, BLOCK_MARKERS):
        return GatewayBlocked(f"content_blocked: 응답 상태 {status}", conversation_id)
    if _has(detail, THROTTLE_MARKERS):
        return GatewayThrottled(f"rate_limited: 응답 상태 {status}", conversation_id)
    return AgentError(f"응답 상태 {status}", conversation_id)


@dataclass(frozen=True)
class AgentSpec:
    name: str
    model: str
    instructions: str
    tools: tuple[dict[str, Any], ...]
    output_name: str
    output_schema: dict[str, Any]
    output_model: type[BaseModel]
    # 게이트웨이 429와 연결 단계 오류를 다시 보낼 최대 횟수(지수 백오프). 에이전트 정의에는 들어가지 않는다.
    throttle_retries: int = 1

    @property
    def uses_container_template(self) -> bool:
        return any(t.get("type") == "code_interpreter" and t.get("container") == CONTAINER_TEMPLATE for t in self.tools)

    @property
    def uses_sandbox(self) -> bool:
        return any(t.get("type") == "function" and t.get("name") == RUN_PYTHON for t in self.tools)

    def definition(self) -> dict[str, Any]:
        definition: dict[str, Any] = {
            "kind": "prompt",
            "model": self.model,
            "instructions": self.instructions,
            "tools": list(self.tools),
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": self.output_name,
                    "strict": True,
                    "schema": self.output_schema,
                }
            },
        }
        if self.uses_container_template:
            definition["structured_inputs"] = {
                CONTAINER_INPUT: {
                    "description": "ID of the pre-created Code Interpreter container used by this run",
                    "required": True,
                    "schema": {"type": "string"},
                }
            }
        return definition


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict[str, Any]
    output: dict[str, Any]


@dataclass(frozen=True)
class AgentRun:
    agent_name: str
    agent_version: str
    conversation_id: str
    output: BaseModel
    tool_calls: list[ToolCall]
    total_tokens: int
    rounds: int
    containers: tuple[str, ...] = ()
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""

    def record(self) -> dict[str, Any]:
        """감사 기록용 요약. 도구 출력 본문은 원천 Blob에 있으므로 남기지 않는다."""
        return {
            "agent_name": self.agent_name,
            "agent_version": self.agent_version,
            "conversation_id": self.conversation_id,
            "rounds": self.rounds,
            "total_tokens": self.total_tokens,
            "containers": list(self.containers),
            "tool_calls": [
                {"name": c.name, "arguments": c.arguments, "error": c.output.get("error")} for c in self.tool_calls
            ],
        }


def _code_digest(args: dict[str, Any]) -> dict[str, Any]:
    """run_python 코드 본문은 기록하지 않는다(가명 값이 들어갈 수 있다). 길이와 해시만 남긴다."""
    code = args.get("code")
    if not isinstance(code, str):
        return {}
    return {"code_chars": len(code), "code_sha256": hashlib.sha256(code.encode("utf-8")).hexdigest()}


def _tokens(response: dict[str, Any]) -> int:
    return int((response.get("usage") or {}).get("total_tokens") or 0)


def _usage(response: dict[str, Any]) -> tuple[int, int, int]:
    usage = response.get("usage") or {}
    return (
        int(usage.get("input_tokens") or 0),
        int(usage.get("output_tokens") or 0),
        int(usage.get("total_tokens") or 0),
    )


def _output_text(response: dict[str, Any], *, itemized: bool = False) -> str:
    if not itemized and (text := response.get("output_text")):
        return text
    return "".join(
        part.get("text", "")
        for item in response.get("output", [])
        if item.get("type") == "message"
        for part in item.get("content", [])
        if not itemized or part.get("type") == "output_text"
    )


def _interpreter_item(item: dict) -> bool:
    kind = item.get("type")
    if kind == "message":
        content = item.get("content")
        return isinstance(content, list) and bool(content) and all(
            isinstance(p, dict) and (
                p.get("type") == "output_text" and isinstance(p.get("text"), str)
                or p.get("type") == "refusal" and isinstance(p.get("refusal"), str)
            ) for p in content
        )
    if kind == "function_call":
        return all(isinstance(item.get(k), str) and item[k].strip() for k in ("name", "call_id", "arguments"))
    return kind == "reasoning" and isinstance(item.get("summary"), list)


def _collect_citations(message: dict, cited: list[str]) -> bool:
    complete = True
    content = message.get("content")
    if not isinstance(content, list):
        complete = False
        content = [content]
    for part in content:
        if not isinstance(part, dict) or "annotations" not in part:
            continue
        annotations = part["annotations"]
        if not isinstance(annotations, list):
            complete = False
            annotations = [annotations]
        for annotation in annotations:
            if not isinstance(annotation, dict):
                complete = False
                continue
            kind = annotation.get("type")
            if not isinstance(kind, str) or not kind.strip():
                complete = False
            if kind != "container_file_citation" and "container_id" not in annotation:
                continue
            cid = annotation.get("container_id")
            if isinstance(cid, str) and cid.strip():
                cited.append(cid)
            else:
                complete = False
            if kind != "container_file_citation":
                complete = False
    return complete


def _collect_containers(response: dict, containers: list[str], *, itemized: bool) -> None:
    items = response.get("output", None if itemized else [])
    if not isinstance(items, list) or (itemized and not items):
        raise AgentError("Incomplete response inventory")
    complete = True
    cited: list[str] = []
    for item in items:
        kind = item.get("type") if isinstance(item, dict) else None
        if kind == "code_interpreter_call":
            cid = item.get("container_id")
            if not isinstance(cid, str) or not cid.strip():
                complete = False
            elif cid not in containers:
                containers.append(cid)
        elif itemized and (not isinstance(item, dict) or not _interpreter_item(item)):
            complete = False
        if kind == "message" and not _collect_citations(item, cited):
            complete = False
    # A citation can precede its call in this list or refer to a previous round.
    # An unmatched citation is a cleanup target, not proof that every call was enumerated.
    for cid in cited:
        if cid not in containers:
            containers.append(cid)
            complete = False
    # Scan the entire list first: valid target IDs may follow a malformed item.
    if not complete:
        raise AgentError("Incomplete response inventory")


class FoundryAgents:
    def __init__(
        self,
        project_endpoint: str,
        token: Callable[[], str],
        *,
        client: httpx.Client | None = None,
        timeout: float = 120.0,
        sleep: Callable[[float], None] = time.sleep,
        retry_throttle: bool = True,
        sandbox: Any | None = None,
    ) -> None:
        self._base = project_endpoint.rstrip("/")
        self._token = token
        self._client = client or httpx.Client(timeout=httpx.Timeout(timeout, connect=CONNECT_TIMEOUT_S))
        self._sleep = sleep
        # False면 429·연결 오류를 다시 보내지 않고 바로 올린다(게이트웨이 프로브).
        self._retry_throttle = retry_throttle
        self._versions: dict[tuple[str, str], str] = {}
        # run_python 도구를 실행할 SandboxRunner. 없으면 run_python을 쓰는 에이전트는 실행 전에 실패한다.
        self._sandbox = sandbox

    def _request(self, method: str, path: str, body: Any) -> httpx.Response:
        return self._client.request(
            method, self._base + path, json=body, headers={"Authorization": f"Bearer {self._token()}"}
        )

    def _call(
        self, method: str, path: str, body: Any = None, conversation_id: str | None = None, *, throttle_retries: int = 1
    ) -> dict[str, Any]:
        try:
            attempt = 0
            while True:
                try:
                    r = self._request(method, path, body)
                except (httpx.ConnectError, httpx.ConnectTimeout):
                    if not self._retry_throttle or attempt >= throttle_retries:
                        raise
                    self._sleep(min(BACKOFF_BASE_S * 2**attempt, MAX_BACKOFF_S))
                else:
                    # 게이트웨이 토큰 한도. 429는 응답을 만들지 않으므로 다시 보내도 입력이 중복되지 않는다.
                    if r.status_code != 429 or not self._retry_throttle or attempt >= throttle_retries:
                        break
                    self._sleep(_backoff(r, attempt))
                attempt += 1
        except httpx.HTTPError as e:
            raise AgentError(f"{method} {path}: {type(e).__name__}", conversation_id) from e
        if r.status_code == 429:
            raise GatewayThrottled(f"rate_limited: {method} {path}", conversation_id)
        if r.status_code >= 400 and _has(r.text, BLOCK_MARKERS):
            raise GatewayBlocked(f"content_blocked: {method} {path}", conversation_id)
        if r.status_code >= 400 and _has(r.text, THROTTLE_MARKERS):
            raise GatewayThrottled(f"rate_limited: {method} {path}", conversation_id)
        if r.status_code >= 400:
            raise AgentError(f"{method} {path}: HTTP {r.status_code} {r.text[:300]}", conversation_id)
        return r.json() if r.content else {}

    def ensure_agent(self, spec: AgentSpec) -> str:
        definition = spec.definition()
        key = (spec.name, json.dumps(definition, sort_keys=True, ensure_ascii=False))
        if key not in self._versions:
            created = self._call(
                "POST",
                f"/agents/{spec.name}/versions?api-version={AGENTS_API_VERSION}",
                {"definition": definition},
                throttle_retries=spec.throttle_retries,
            )
            self._versions[key] = str(created.get("version", ""))
        return self._versions[key]

    @staticmethod
    def _invoke(call: dict[str, Any], handlers: Mapping[str, ToolHandler]) -> tuple[dict[str, Any], dict[str, Any]]:
        try:
            args = json.loads(call.get("arguments") or "{}")
        except json.JSONDecodeError:
            return {}, {"error": "invalid_arguments"}
        if not isinstance(args, dict):
            return {}, {"error": "invalid_arguments"}
        handler = handlers.get(call.get("name", ""))
        if handler is None:
            return args, {"error": "unknown_tool"}
        try:
            return args, handler(args)
        except Exception:  # noqa: BLE001 - 예외 내용은 모델에 노출하지 않는다
            return args, {"error": "tool_failed"}

    def run(
        self,
        spec: AgentSpec,
        input_text: str,
        handlers: Mapping[str, ToolHandler],
        *,
        max_rounds: int = 6,
        register: Register | None = None,
    ) -> AgentRun:
        if spec.uses_sandbox and self._sandbox is None:
            raise AgentError("sandbox_disabled")
        version = self.ensure_agent(spec)
        conversation_id = self._call("POST", "/openai/v1/conversations", {}, throttle_retries=spec.throttle_retries)["id"]
        containers: list[str] = []
        container_id: str | None = None
        sandbox_target: str | None = None
        with self._tagged(conversation_id, containers):
            if spec.uses_container_template:
                created = self._call(
                    "POST",
                    "/openai/v1/containers",
                    {"name": spec.name, "expires_after": CONTAINER_EXPIRES_AFTER},
                    conversation_id,
                    throttle_retries=spec.throttle_retries,
                )
                container_id = created.get("id")
                if not isinstance(container_id, str) or not container_id:
                    raise AgentError("Incomplete container creation")
                containers.append(container_id)
            elif spec.uses_sandbox:
                # 컨테이너 생성 자리. 대상은 containers에 같이 넣어 register·정리·삭제 증명이 똑같이 다룬다.
                try:
                    sandbox_target = self._sandbox.open()
                except Exception as e:  # noqa: BLE001 - 원인 문구(ID 포함 가능)는 메시지에 넣지 않는다
                    raise AgentError(f"sandbox_open_failed: {type(e).__name__}") from e
                containers.append(sandbox_target)
        if register is not None:
            try:
                register(conversation_id, list(containers))
            except Exception:
                # 등록이 안 됐으니 아무도 지우지 않는 대상이다. 정리 실패는 삼키고 원래 예외를 그대로 올린다.
                for cid in containers:
                    with suppress(Exception):
                        self.delete_container(cid)
                self.delete_conversation(conversation_id)
                raise
        with self._tagged(conversation_id, containers):
            if sandbox_target is not None:
                handlers = {**handlers, RUN_PYTHON: self._run_python_handler(sandbox_target)}
            return self._loop(spec, version, conversation_id, input_text, handlers, max_rounds, containers, container_id)

    def _run_python_handler(self, target: str) -> ToolHandler:
        def run_python(args: dict[str, Any]) -> dict[str, Any]:
            code = args.get("code")
            if not isinstance(code, str) or not code.strip():
                return {"error": "invalid_arguments"}
            return self._sandbox.run_python(target, code)

        return run_python

    @staticmethod
    @contextmanager
    def _tagged(conversation_id: str, containers: list[str]):
        try:
            yield
        except AgentError as e:
            raise type(e)(str(e), conversation_id, tuple(containers)) from e
        except Exception as e:  # noqa: BLE001 - 정리(컨테이너 삭제·대화 기록)에 필요한 ID를 잃지 않는다
            raise AgentError(f"예상치 못한 오류: {type(e).__name__}", conversation_id, tuple(containers)) from e

    def delete_container(self, container_id: str) -> bool:
        """Code Interpreter 컨테이너(가명 집계 데이터가 올라간 곳)를 즉시 삭제한다. 실패해도 예외 없음.

        "sandbox:<id>" 대상은 SandboxRunner로 지운다.
        """
        if is_sandbox_target(container_id):
            return bool(self._sandbox.delete(container_id)) if self._sandbox is not None else False
        try:
            return bool(self._call("DELETE", f"/openai/v1/containers/{container_id}").get("deleted"))
        except AgentError:
            return False

    def _status(self, method: str, path: str) -> int | None:
        try:
            r = self._client.request(method, self._base + path, headers={"Authorization": f"Bearer {self._token()}"})
        except Exception:  # noqa: BLE001 - 토큰 발급·네트워크 실패도 결과(None)로 돌려준다
            return None
        return r.status_code

    def delete_conversation(self, conversation_id: str) -> str:
        """대화(입력·출력 항목 포함)를 삭제한다. deleted | absent(이미 없음) | failed. 예외 없음."""
        status = self._status("DELETE", f"/openai/v1/conversations/{conversation_id}")
        if status == 404:
            return "absent"
        return "deleted" if status is not None and status < 400 else "failed"

    def conversation_exists(self, conversation_id: str) -> bool | None:
        """삭제 검증용. 알 수 없으면 None."""
        status = self._status("GET", f"/openai/v1/conversations/{conversation_id}")
        if status == 404:
            return False
        return True if status is not None and status < 400 else None

    def container_exists(self, container_id: str) -> bool | None:
        """Only a 404 from this container's endpoint confirms absence."""
        if is_sandbox_target(container_id):
            return self._sandbox.exists(container_id) if self._sandbox is not None else None
        status = self._status("GET", f"/openai/v1/containers/{container_id}")
        if status == 404:
            return False
        return True if status is not None and 200 <= status < 300 else None

    def _loop(
        self,
        spec: AgentSpec,
        version: str,
        conversation_id: str,
        input_text: str,
        handlers: Mapping[str, ToolHandler],
        max_rounds: int,
        containers: list[str],
        container_id: str | None = None,
    ) -> AgentRun:
        ref = {"type": "agent_reference", "name": spec.name}
        # Sandbox 경로도 같은 응답 항목 검사·컨테이너 수집을 거친다(스펙 5.8).
        itemized = spec.uses_sandbox or any(tool.get("type") == "code_interpreter" for tool in spec.tools)
        if version:
            # 이 프로세스가 만든 버전에 고정한다. 이름만 쓰면 최신 버전이라 배포 중 옛 인스턴스가 새 지시문으로 돈다.
            ref["version"] = version

        def respond(payload: Any) -> dict[str, Any]:
            body = {"agent_reference": ref, "conversation": conversation_id, "input": payload}
            if container_id:
                body["structured_inputs"] = {CONTAINER_INPUT: container_id}
            response = self._call(
                "POST", "/openai/v1/responses", body, conversation_id, throttle_retries=spec.throttle_retries
            )
            known = len(containers)
            try:
                _collect_containers(response, containers, itemized=itemized)
            finally:
                if container_id and len(containers) > known:
                    log.warning("unexpected_container")
            if itemized and response.get("status") != "completed":
                raise _status_error(response, conversation_id)
            return response

        response = respond(input_text)
        inp, out, tokens = _usage(response)
        tool_calls: list[ToolCall] = []
        rounds = 0
        while pending := [o for o in response.get("output", []) if o.get("type") == "function_call"]:
            if rounds >= max_rounds:
                raise AgentError(f"도구 호출 라운드 한도({max_rounds}) 초과", conversation_id)
            rounds += 1
            outputs = []
            for call in pending:
                args, result = self._invoke(call, handlers)
                if call.get("name") == RUN_PYTHON and spec.uses_sandbox:
                    args = _code_digest(args)
                tool_calls.append(ToolCall(call.get("name", ""), args, result))
                outputs.append(
                    {
                        "type": "function_call_output",
                        "call_id": call["call_id"],
                        "output": json.dumps(result, ensure_ascii=False),
                    }
                )
            response = respond(outputs)
            i, o, t = _usage(response)
            inp, out, tokens = inp + i, out + o, tokens + t

        if response.get("status") != "completed":
            raise _status_error(response, conversation_id)
        try:
            output = spec.output_model.model_validate_json(_output_text(response, itemized=itemized))
        except ValidationError as e:
            raise AgentError("출력이 스키마와 맞지 않음", conversation_id) from e
        return AgentRun(
            spec.name, version, conversation_id, output, tool_calls, tokens, rounds, tuple(containers),
            input_tokens=inp, output_tokens=out, model=spec.model,
        )
