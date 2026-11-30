"""심사역 결정 채팅 에이전트(설계: docs/superpowers/specs/2026-11-08-officer-chat-design.md).

- 도구 없이 콘솔이 만든 가명 스냅샷만 근거로 답한다. 승인·거절은 심사역이 결정 폼으로 한다.
- 대화는 답을 받은 뒤(실패해도) 바로 지운다. 대화 기록은 브라우저에만 남는다.
"""

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict

from agents.officer_facts import SETTLEMENT_RATE, counteroffer, evidence_menu
from agents.officer_topics import scoped, topic_lines
from agents.runtime import AgentError, AgentSpec
from shared.opinions import CURRENT

OFFICER_AGENT = "officer-assistant"
# 게이트웨이 429는 런타임이 지수 백오프로 최대 5번 다시 보낸다(조기경보와 같은 값).
CHAT_THROTTLE_RETRIES = 5
MAX_SELECTED_PATHS = 6
# 모델이 객체·배열 항목 경로(예: policy.reason_codes.0)를 고르면 그 아래 값을 이 개수까지만 펼친다.
MAX_EXPANDED_CHILDREN = 8
_RATE_QUESTION = re.compile(r"정산\s*(?:입금\s*)?대사\s*(?:율|비율)|^대사율|pg_reconciliation_ratio|"
                            r"\bsettlement\s+reconciliation\s+(?:rate|ratio|percentage)\b", re.I)

INSTRUCTIONS = ("Select up to six relevant verified evidence paths from the USD "
                "snapshot. Return only one exact key per line, no prose or amounts. Use dotted paths with "
                "numeric list indexes, for example policy.reason_codes.0.message, cashflow.capacity.short_months, "
                "cashflow.features.mkt_return_rate_90d or agent_opinion.officer_checks.0. Never propose "
                "alternative credit terms or infer an officer decision.")

ANSWER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
    "additionalProperties": False,
}


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str


def officer_spec(model: str) -> AgentSpec:
    return AgentSpec(
        name=OFFICER_AGENT,
        model=model,
        instructions=INSTRUCTIONS,
        tools=(),
        output_name="officer_answer",
        output_schema=ANSWER_SCHEMA,
        output_model=Answer,
        throttle_retries=CHAT_THROTTLE_RETRIES,
    )


@dataclass(frozen=True)
class ChatAnswer:
    answer: str
    input_tokens: int
    output_tokens: int


def _full_request_answer(snapshot: Mapping[str, Any]) -> str:
    opinion = snapshot.get("agent_opinion") or {}
    rec = opinion.get("recommendation")
    if opinion.get("state") == "legacy":
        return "The historical opinion is not a recommendation on the full request."
    answer = {
        "approve": "The reviewed opinion supports approving the full request.",
        "refer": "Defer judgment on the full request until the outstanding evidence is verified.",
        "decline": "The reviewed opinion does not support approval of the full request.",
    }.get(rec, "There is no current reviewed opinion on the full request.")
    policy = snapshot.get("policy") or {}
    requested = (snapshot.get("application") or {}).get("requested_amount_cents")
    limit = policy.get("max_amount_cents")
    if rec == "decline" and isinstance(requested, int) and isinstance(limit, int) and requested > limit:
        return answer + " The request exceeds the policy limit."
    if rec == "refer" and any(r.get("code") == "R108" for r in policy.get("reason_codes") or ()):
        return answer + " Compare unmatched settlements with bank transactions (policy R108)."
    return answer


def selected_paths(text: str, menu: Mapping[str, str]) -> list[str]:
    """모델이 고른 경로 중 메뉴에 있는 것만 남긴다. 틀린 경로 하나 때문에 맞는 근거를 버리지 않는다."""
    picked: list[str] = []
    for line in text.strip().splitlines()[:MAX_SELECTED_PATHS]:
        key = line.strip().strip("-*•` ").removeprefix("snapshot.")
        if not key:
            continue
        if key in menu:
            found = [key]
        else:
            children = [k for k in menu if k.startswith(key.rstrip(".") + ".")]
            found = children if len(children) <= MAX_EXPANDED_CHILDREN else []
        picked.extend(k for k in found if k not in picked)
    return picked


def answer_topic(snapshot: Mapping[str, Any], topic: str, language: str = "en") -> str:
    """제안 칩 답변. 모델을 부르지 않고 서버가 정해진 근거를 고른다. language는 콘솔 호출 규약용이며 답은 항상 영어다."""
    snapshot = scoped(snapshot)
    lines = [_full_request_answer(snapshot), *topic_lines(snapshot, topic)]
    if len(lines) == 1:
        lines.append("No additional verified evidence selected.")
    if snapshot.get("truncated"):
        lines.append("Some records were omitted.")
    return "\n".join(lines)


class OfficerChat:
    def __init__(self, runner: Any, model: str) -> None:
        self._runner = runner
        self._spec = officer_spec(model)

    def ask(self, snapshot: Mapping[str, Any], history: Sequence[Mapping[str, Any]], question: str,
            language: str = "en", *, mask: Callable[[str], str] | None = None) -> ChatAnswer:
        # language는 콘솔 호출 규약용이며 답은 항상 영어다.
        # 질문·앞선 대화는 심사역이 쓴 자유 문장이라 mask(그 건의 가명처리기)가 있으면 가려서 보낸다.
        if mask is not None:
            question = mask(question)
            history = [{**turn, "text": mask(str(turn.get("text", "")))} for turn in history]
        requested = (snapshot.get("application") or {}).get("requested_amount_cents")
        snapshot = scoped(snapshot)
        menu = evidence_menu(snapshot)
        lines = [_full_request_answer(snapshot)]
        if _RATE_QUESTION.search(question):
            lines.append(menu[SETTLEMENT_RATE])

        if ((snapshot.get("agent_opinion") or {}).get("recommendation") not in CURRENT
                and re.search(r"권고|추천|의견|recommend|opinion", question, re.I)):
            return ChatAnswer("\n".join(lines), 0, 0)
        history = [turn for turn in history if not counteroffer(str(turn.get("text", "")), requested, usd=True)]
        if counteroffer(question, requested, usd=True):
            question = "Explain the reviewed opinion on the full request and the next checks."
        payload = json.dumps({"snapshot": snapshot, "history": list(history), "question": question,
                              "answer_language": "en"}, ensure_ascii=False)
        try:
            run = self._runner.run(self._spec, payload, {})
        except AgentError as e:
            self._delete(e.conversation_id)
            raise
        self._delete(run.conversation_id)
        output: Answer = run.output  # type: ignore[assignment]
        keys = selected_paths(output.answer, menu)
        if keys:
            for key in keys:
                if menu[key] not in lines:
                    lines.append(menu[key])
        elif len(lines) == 1:
            lines.append("No additional verified evidence selected.")
        if snapshot.get("truncated"):
            lines.append("Some records were omitted.")
        return ChatAnswer("\n".join(lines), run.input_tokens, run.output_tokens)

    def _delete(self, conversation_id: str | None) -> None:
        if not conversation_id:
            return
        try:
            self._runner.delete_conversation(conversation_id)
        except Exception:  # noqa: BLE001 - 삭제 실패로 답을 버리지 않는다(입력은 가명 스냅샷)
            pass
