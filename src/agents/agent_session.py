"""Shared agent tools, runner contract and per-session resource cleanup."""

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from agents.runtime import AgentError, AgentRun, AgentSpec, Register, ToolHandler
from shared.errors import safe_error


def _fn(name: str, description: str, properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "function",
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
        "strict": True,
    }


class AgentRunner(Protocol):
    def run(self, spec: AgentSpec, input_text: str, handlers: Mapping[str, ToolHandler], *,
            register: Register | None = None) -> AgentRun: ...
    def delete_container(self, container_id: str) -> bool: ...


TargetCheckpoint = Callable[[list[str], list[dict[str, Any]], bool], None]


class _Session:
    def __init__(self, runner: AgentRunner, checkpoint: TargetCheckpoint | None = None,
                 register: Register | None = None) -> None:
        self.runner = runner
        self.checkpoint = checkpoint
        self.register = register
        self.conversations: list[str] = []
        self.containers: list[dict[str, Any]] = []

    def cleanup(self, conversation_id: str | None, containers: Sequence[str], *, complete: bool) -> None:
        if conversation_id:
            self.conversations.append(conversation_id)
        checked = []
        for cid in containers:
            try:
                deleted = bool(self.runner.delete_container(cid))
            except Exception:  # noqa: BLE001
                deleted = False
            checked.append({"id": cid, "deleted": deleted})
        self.containers.extend(checked)
        if self.checkpoint:
            self.checkpoint([conversation_id] if conversation_id else [], checked, complete and bool(conversation_id))

    def run(self, spec: AgentSpec, text: str, handlers: Mapping[str, ToolHandler]) -> tuple[AgentRun | None, str | None]:
        kwargs: dict[str, Any] = {}
        register_error: list[Exception] = []
        if self.register is not None:
            register = self.register

            def guarded(conversation_id: str, container_ids: list[str]) -> None:
                try:
                    register(conversation_id, container_ids)
                except Exception as e:
                    register_error.append(e)
                    raise

            kwargs["register"] = guarded
        try:
            run = self.runner.run(spec, text, handlers, **kwargs)
        except Exception as e:  # noqa: BLE001 - 토큰 발급 실패 등도 심사 흐름을 멈추지 않는다
            if register_error:
                # 런타임이 빈 대상을 이미 지웠다. 끝난 동의를 체크포인트하면 repair 경로가 열리므로 정리하지 않는다.
                raise register_error[0]
            if isinstance(e, AgentError):
                conversation, containers, error = e.conversation_id, e.containers, str(e)[:300]
            else:
                conversation, containers, error = None, (), safe_error(e)
        else:
            self.cleanup(run.conversation_id, run.containers, complete=True)
            return run, None
        # Do not chain a private runner error into a checkpoint exception.
        self.cleanup(conversation, containers, complete=False)
        return None, error
