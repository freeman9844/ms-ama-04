"""완납 재생의 완료 전이와 재전달 가능한 동의 종료·상환 확정 정산."""

from typing import Any

from journey.activities import Deps, checkpoint_purpose_end, retry_purpose_end, update_doc
from journey.monitoring_common import LOANS, _log_ref, log


class PayoffCheckpointFailed(RuntimeError):
    """재생 결과는 저장됐지만 정산의 다음 단계를 원래 명령으로 재시도해야 한다."""


def _fully_paid(loan: dict) -> bool:
    schedule = (loan.get("repayment") or {}).get("schedule") or []
    return bool(schedule) and all(item["status"] == "paid" for item in schedule)


def _complete_replay(loan: dict) -> None:
    # 저장소 장애 뒤의 추가 쓰기에 의존하지 않도록 완료 전이에 정산 의도를 함께 남긴다.
    mon = loan["monitoring"]
    mon.update(status="completed", completed_at=loan["updated_at"])
    if _fully_paid(loan):
        mon["payoff_pending"] = "consents"


def _payoff_due(loan: dict, replay_id: str | None) -> bool:
    mon = loan.get("monitoring") or {}
    return (not loan.get("repaid_at") and mon.get("status") == "completed"
            and mon.get("replay_id") == replay_id and _fully_paid(loan))


def _checkpoint_payoff_consents(deps: Deps, loan: dict) -> bool:
    """전송 대기를 모두 기록한 뒤, 발송 전에 상환 완료 기록만 남았음을 확정한다."""
    loan_id = loan["id"]
    replay_id = loan["monitoring"].get("replay_id")
    ids = [loan.get("underwriting_consent_id"), *(loan.get("monitoring_consent_ids") or []), loan["monitoring"].get("consent_id")]
    checkpoint_failed = False
    pending = []
    for cid in dict.fromkeys(c for c in ids if c):
        try:
            if checkpoint_purpose_end(deps, cid, "loan_repaid", "system:monitoring",
                                      requested_at=loan["monitoring"].get("completed_at")):
                pending.append(cid)
        except Exception as exc:
            log.warning("상환 완료 목적 종료 기록 실패 ref=%s reason=%s", _log_ref(cid), type(exc).__name__)
            checkpoint_failed = True

    def advance(doc: dict) -> bool | None:
        if not _payoff_due(doc, replay_id) or doc["monitoring"].get("payoff_pending") == "repaid_at":
            return False
        doc["monitoring"]["payoff_pending"] = "repaid_at"

    if not checkpoint_failed:
        saved = update_doc(deps.store, LOANS, loan_id, loan_id, advance)
        if not saved or not _payoff_due(saved, replay_id):
            return False
    # 일부 동의의 기록이 실패해도 나머지는 보낸다. 전송 실패는 동의별 타이머 복구 대상이다.
    for cid in pending:
        try:
            retry_purpose_end(deps, cid)
        except Exception as exc:
            log.warning("상환 완료 목적 종료 명령 실패 ref=%s reason=%s", _log_ref(cid), type(exc).__name__)
    if checkpoint_failed:
        raise PayoffCheckpointFailed("Purpose end checkpoint failed")
    return True


def _settle_payoff(deps: Deps, loan_id: str, replay_id: str | None = None) -> bool:
    """완납 재생의 동의 대기 기록과 repaid_at 확정을 분리한다. 재전달은 저장된 단계부터 시작한다."""
    try:
        loan = deps.store.read(LOANS, loan_id, loan_id)
        if not loan:
            return False
        mon = loan.get("monitoring") or {}
        if replay_id is None:
            replay_id = mon.get("replay_id")
        if not _payoff_due(loan, replay_id):
            return False
        if mon.get("payoff_pending") != "repaid_at" and not _checkpoint_payoff_consents(deps, loan):
            return False
    except PayoffCheckpointFailed:
        raise
    except Exception as exc:
        log.warning("상환 완료 정산 준비 실패 ref=%s reason=%s", _log_ref(loan_id), type(exc).__name__)
        raise PayoffCheckpointFailed("Payoff checkpoint failed") from None
    settled = False

    def mark(doc: dict[str, Any]) -> bool | None:
        nonlocal settled
        settled = False
        if not _payoff_due(doc, replay_id) or doc["monitoring"].get("payoff_pending") != "repaid_at":
            return False
        now = deps.clock().isoformat()
        doc["monitoring"].pop("payoff_pending", None)
        doc.update(repaid_at=now, updated_at=now)
        settled = True

    try:
        update_doc(deps.store, LOANS, loan_id, loan_id, mark)
    except Exception as exc:
        log.warning("상환 완료 정산 기록 실패 ref=%s reason=%s", _log_ref(loan_id), type(exc).__name__)
        raise PayoffCheckpointFailed("Payoff write failed") from None
    return settled
