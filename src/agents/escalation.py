"""조기경보 단계별 자동 대응(스펙 §5, L4 결정적 정책). LLM 없이 단계 판정·고정 안내 문구·시뮬레이션 시각 연락만 한다.

- 1단계: 이 재생에서 처음 높음 경보 → 잔고 부족 예상 알림(+ 이후 회차 5일 전 추가 안내).
- 2단계: 직전 경보와 이번 경보가 모두 높음 → 상환일 이동·분할납부 안내와 셀프 상환 플랜 링크.
- 각 단계는 재생마다 한 번만 쓴다(deferred여도 쓴 것으로 본다).
- 자동 발송은 시뮬레이션 날짜 10:00 KST에 보낸 것으로 보고 공정 연락 규칙(collections.fair_check)을 적용한다.
"""

from collections.abc import Mapping, Sequence
from datetime import date, datetime, time
from typing import Any

from agents.collections import KST, remind
from shared.money import format_usd

SIM_HOUR = 10

def sim_now(on: date) -> datetime:
    """자동 발송 시각: 시뮬레이션 날짜 10:00 KST."""
    return datetime.combine(on, time(SIM_HOUR), tzinfo=KST)


def next_stage(severities: Sequence[str], escalation: Mapping[str, Any]) -> int | None:
    """이번 경보로 보낼 단계. severities는 이 재생 경보의 심각도(이번 것 포함, 순서대로)."""
    if not severities or severities[-1] != "high":
        return None
    if not isinstance(escalation.get("stage1"), dict):
        return 1
    if not isinstance(escalation.get("stage2"), dict) and len(severities) >= 2 and severities[-2] == "high":
        return 2
    return None


def stage_message(stage: int, *, due_on: date, amount: int, balance: int | None, link: str) -> tuple[str, str]:
    """단계 안내 (script_id, 문구). 1단계는 예상 잔고가 있을 때만 금액을 넣는다."""
    if stage == 1:
        funds = f" (projected balance: {format_usd(balance)})" if balance is not None else ""
        return "balance_warning", (f"Please check your available funds{funds} before the "
                                   f"{format_usd(amount)} payment on {due_on}. Contact us if you need support.")
    if stage == 2:
        return "self_plan_offer", (f"Review available options for your {format_usd(amount)} payment on {due_on}. "
                                   f"You may also keep the current schedule. {link}")
    raise ValueError(f"unknown stage: {stage}")


def plan_link(applicant_id: str) -> str:
    return f"/borrower/{applicant_id}/plans"


def auto_contact(ref: str, script_id: str, text: str, contacts: Sequence[Mapping[str, Any]], on: date) -> dict[str, Any]:
    """조기경보 자동 발송 기록. 시간대는 시뮬레이션 10:00, 횟수는 7일 7회로 검사한다(걸리면 deferred, 재시도 없음)."""
    return remind(ref, contacts, on, sim_now(on), script_id=script_id, by="early_warning", text=text)
