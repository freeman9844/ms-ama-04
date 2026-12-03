"""조기경보 단계별 자동 대응(스펙 §5, L4 결정적 정책). LLM 없이 단계 판정·고정 안내 문구·시뮬레이션 시각 연락만 한다.

- 1단계: 이 재생에서 처음 높음 경보 → 잔고 부족 예상 알림(+ 이후 회차 5일 전 추가 안내).
- 2단계: 직전 경보와 이번 경보가 모두 높음 → 상환일 이동·분할납부 안내와 셀프 상환 플랜 링크.
- 3단계: 신청 때 자동 조정에 동의한 대출만, 최근 경보 3번이 모두 높고 2단계를 이미 거쳤을 때 → 다음 회차 분할.
- 동의(auto_adjust=on) 대출은 2·3단계를 안내 대신 자동 적용하고 통지(auto_move_notice·auto_split_notice)만 보낸다.
- 각 단계는 재생마다 한 번만 쓴다(deferred여도 쓴 것으로 본다).
- 자동 발송은 시뮬레이션 날짜 10:00 KST에 보낸 것으로 보고 공정 연락 규칙(collections.fair_check)을 적용한다.
"""

from collections.abc import Mapping, Sequence
from datetime import date, datetime, time
from typing import Any

from agents.collections import KST, remind
from shared.money import format_usd

SIM_HOUR = 10
# 동의 대출에서 단계별로 자동 적용하는 조정 방식.
AUTO_OPTION: dict[int, str] = {2: "move", 3: "split"}

def sim_now(on: date) -> datetime:
    """자동 발송 시각: 시뮬레이션 날짜 10:00 KST."""
    return datetime.combine(on, time(SIM_HOUR), tzinfo=KST)


def next_stage(severities: Sequence[str], escalation: Mapping[str, Any], *, auto_adjust: bool = False) -> int | None:
    """이번 경보로 보낼 단계. severities는 이 재생 경보의 심각도(이번 것 포함, 순서대로).

    3단계는 auto_adjust가 참일 때만 보며, 2단계 기록이 있으면(적용·건너뜀·보류 모두) 쓴 것으로 본다.
    """
    if not severities or severities[-1] != "high":
        return None
    if not isinstance(escalation.get("stage1"), dict):
        return 1
    if not isinstance(escalation.get("stage2"), dict):
        return 2 if len(severities) >= 2 and severities[-2] == "high" else None
    if (auto_adjust and not isinstance(escalation.get("stage3"), dict)
            and len(severities) >= 3 and all(s == "high" for s in severities[-3:])):
        return 3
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


_AUTO_BASIS = "Under the automatic schedule adjustment you agreed to when you applied,"
_AUTO_OFF = "You can turn off future adjustments here:"


def auto_adjust_message(option: str, *, before: Sequence[Mapping[str, Any]], after: Sequence[Mapping[str, Any]],
                        link: str) -> tuple[str, str]:
    """자동 조정 통지 (script_id, 문구). before·after는 plan_history 항목({key, due_on, amount_cents}) 형식이다.

    날짜·금액·링크만 넣고 개인 식별 정보는 넣지 않는다.
    """
    if option == "move":
        first, moved = before[0], after[0]
        later = len(before) - 1
        rest = f", along with {later} later installment{'s' if later > 1 else ''}" if later else ""
        return "auto_move_notice", (f"{_AUTO_BASIS} your {format_usd(first['amount_cents'])} payment due {first['due_on']} "
                                    f"has moved to {moved['due_on']}{rest}. {_AUTO_OFF} {link}")
    if option == "split":
        original, (part1, part2) = before[0], after
        return "auto_split_notice", (f"{_AUTO_BASIS} your {format_usd(original['amount_cents'])} payment due "
                                     f"{original['due_on']} is now split into {format_usd(part1['amount_cents'])} due "
                                     f"{part1['due_on']} and {format_usd(part2['amount_cents'])} due {part2['due_on']}. "
                                     f"{_AUTO_OFF} {link}")
    raise ValueError(f"unknown auto-adjust option: {option}")


def plan_link(applicant_id: str) -> str:
    return f"/borrower/{applicant_id}/plans"


def auto_contact(ref: str, script_id: str, text: str, contacts: Sequence[Mapping[str, Any]], on: date) -> dict[str, Any]:
    """조기경보 자동 발송 기록. 시간대는 시뮬레이션 10:00, 횟수는 7일 7회로 검사한다(걸리면 deferred, 재시도 없음)."""
    return remind(ref, contacts, on, sim_now(on), script_id=script_id, by="early_warning", text=text)
