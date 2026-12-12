"""재생·상환·결정 처리에서 함께 쓰는 저장소 접근과 대기 항목 갱신."""

import hashlib
import logging
from typing import Any

from pydantic import ValidationError

from journey.activities import _USD_TRANSACTIONS, Deps, raw_container
from journey.holds import HOLD_ORDER, held_status, pending_holds
from shared.contracts import UsdTransaction
from shared.product_context import product_tags

log = logging.getLogger("journey.monitoring")
LOANS, ALERTS = "loans", "alerts"
WRITE_ATTEMPTS = 3  # 동시 수정(etag 불일치) 때 다시 읽고 판단하는 횟수


def _meta(record):
    return product_tags(record)


def _installment(ledger):
    return ledger["installment_cents"]


def _account_flow(flow):
    try:
        return _USD_TRANSACTIONS.validate_python(flow)
    except ValidationError:
        pass
    raise ValueError("invalid_account_flow")


def _stored_flow(deps: Deps, consent_id: str) -> list[UsdTransaction]:
    flow = deps.raw.get_json(raw_container(consent_id), "flow.json")
    if flow is None:
        raise RuntimeError(f"사후 흐름 없음: {consent_id}")
    return _account_flow(flow)


def _log_ref(identifier: str) -> str:
    return hashlib.sha256(identifier.encode()).hexdigest()[:12]


def _case_holds(loan: dict[str, Any], cases: list[dict[str, Any] | None]) -> list[str]:
    pending = {h for case in cases or [None] for h in pending_holds(loan, case)}
    return [h for h in HOLD_ORDER if h in pending]


def _refresh_hold(deps: Deps, loan_id: str) -> None:
    """멈춘(paused·awaiting_customer) 재생의 대기 항목을 다시 계산해 상태를 갱신한다(모두 끝나면 awaiting_resume).

    결정 처리와 주차 처리는 각자 자기 쓰기를 마친 뒤 이 함수를 부른다. 어느 순서로 겹쳐도 나중 쪽이 앞쪽의 쓰기를 본다.
    """
    for _ in range(WRITE_ATTEMPTS):
        loan = deps.store.read(LOANS, loan_id, loan_id)
        mon = (loan or {}).get("monitoring") or {}
        if mon.get("status") not in ("paused", "awaiting_customer"):
            return
        # pause_alert_id: 미납 추심 배포 전에 멈춘 대출 문서의 키
        case_id = mon.get("pause_case_id") or mon.get("pause_alert_id")
        ids = mon.get("pause_case_ids") or ([case_id] if case_id else [])
        holds = _case_holds(loan, [deps.store.read(ALERTS, cid, loan_id) for cid in ids])
        status = held_status(holds)
        if status == mon["status"] and holds == mon.get("holds"):
            return
        mon.update(status=status, holds=holds)
        loan["updated_at"] = deps.clock().isoformat()  # type: ignore[index]
        if deps.store.replace(LOANS, loan, loan.get("_etag")):  # type: ignore[union-attr]
            return
    log.warning("동시 수정이 이어져 대기 항목을 갱신하지 못함: %s", loan_id)
