"""대출 사후 모니터링 처리(스펙 §3.3). 큐·Service Bus 트리거가 부르며 외부 I/O는 Deps 포트로만 한다.

흐름: monitoring-replay 큐 → handle_replay(심사 동의 토큰 재발급·흐름 수집, 상환 원장, 1주차 메시지 발행)
      → flow.updated(세션=loan_id) → process_week(탐지기 → 새 트리거면 EW 에이전트 → 경보 저장·alert.raised
        → 높음 경보 단계(1: 잔고 부족 예상 알림, 2: 셀프 상환 플랜 안내·제안. 자동 조정에 동의한 대출은 2: 상환일 이동,
          3: 다음 회차 분할을 바로 적용하고 통지) 자동 발송,
        상환 원장 → 안내 발송·납부/미납 판정 → 미납이면 추심 건 저장·repayment.updated)
      → repayment.updated(세션=loan_id) → run_collections(추심 에이전트 제안 → 제안서. 저위험 첫 연체(autonomy_for)면
        사전 승인 문구를 바로 보내고, 아니면 심사역 승인을 기다린다)
      → restructure-decisions 큐 → handle_restructure_decision(kind별 결정: 추심 제안 승인·수정·반려, 재조정 결정,
        고객 플랜 선택, 플랜 변경 승인·반려, 고객 응답 없이 계속). 승인된 플랜 변경은 _mask_and_flow가 아직 공개되지 않은
        흐름에 덧씌운다.
EW 경보 자체는 심사역 검토용이다. 차주 연락은 상환 안내(3일 전, 1단계 뒤 5일 전), 높음 경보 단계 안내(사전 승인 템플릿),
심사역이 승인한 추심 문구, 저위험 첫 연체에 자동 발송한 사전 승인 추심 문구뿐이다. alert.raised는 발행만 하고 구독자가 없다.
주차가 끝나면(미납이면 추심 제안까지) _after_week가 다음 주차로 갈지 정한다. 대기 항목(journey.holds: 추심 승인·
고객 응답·플랜 변경 승인·재조정 결정)이 있으면 재생은 paused(또는 awaiting_customer)로 멈추고, 항목이 모두 끝나면
awaiting_resume에서 resume·stop 요청을 기다린다. 미납이면 추심 제안이 심사역 승인을 기다리므로 멈춘다(자동 발송한 건은 멈추지 않는다).
Service Bus가 꺼져 있으면(deps.events is None) handle_replay가 같은 처리를 순서대로 직접 한다.
"""

import hashlib
import json
import logging
import time
from collections.abc import Callable, Mapping
from copy import deepcopy
from datetime import date, timedelta
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from agents.collections import (
    MAX_CONTACTS_PER_7_DAYS,
    CollectionsContext,
    RepaymentCase,
    act,
    autonomy_for,
    build_proposal,
    fair_check,
    remind,
    settle_proposal,
)
from agents.data_assembly import SourceError, build_pseudonymizer
from agents.early_warning import EwContext, EwResult
from agents.incident import incident_id, new_watch, watch_week
from agents.pretranslate import load_case_raw
from agents.usd_early_warning import investigate_usd
from agents.usd_monitoring import UsdObservation, observe_usd
from shared.auto_adjust import AUTO_ADJUST_TERMS_VERSION, auto_adjust_state
from shared.contracts import UsdProduct, UsdTransaction
from shared.money import format_usd
from shared.usd_source import UsdMarketFlow, UsdPgFlow, UsdProfile
from shared.product_context import is_usd, product_tags, require_product
from agents.escalation import (
    AUTO_OPTION, auto_adjust_message, auto_contact, next_stage, plan_link, sim_now, stage_message,
)
from agents.monitoring import WEEKS, week_window
from agents.repayment import current_quoted_installment, early_reminder_on, item_amount, item_key, reminder_on, usd_schedule, week_events
from agents.repayment_plan import AmbiguousScheduledDebit, apply_change, apply_plan, plan_options
from journey.activities import (
    _USD_TRANSACTIONS,
    ENDED_CONSENT,
    Conflict,
    ConsentEnded,
    Deps,
    _drop_if_consent_ended,
    checkpoint_purpose_end,
    put_consent_raw,
    run_consent_agent,
    raw_container,
    retry_purpose_end,
    update_doc,
)
from journey.holds import HOLD_ORDER, held_status, pending_holds
from journey.models import (
    USD_MONITORING_SCOPES,
    OFFICER_MESSAGE,
    AlertRaised,
    AutoAdjustWithdraw,
    CollectionsDecision,
    FlowUpdated,
    OfferExpire,
    PlanChoice,
    PlanDecision,
    REPLAY_HELD,
    UsdRepaymentUpdated,
    ReplayRequest,
    RestructureDecision,
    replay_held,
    replay_in_progress,
)

log = logging.getLogger("journey.monitoring")
LOANS, ALERTS = "loans", "alerts"
TOPIC_FLOW, TOPIC_ALERT, TOPIC_REPAYMENT = "flow.updated", "alert.raised", "repayment.updated"
AUTO_SEND_REASON = "Auto-sent: first missed installment with a pre-approved script"


class OutOfOrder(RuntimeError):
    """앞 주차가 처리되지 않았다. 메시지를 되돌려 재시도하게 한다."""


def _meta(record):
    return product_tags(record)


def _installment(ledger):
    return ledger["installment_cents"]


def _command(deps, body, model):
    raw = json.loads(body)
    if not isinstance(raw, dict):
        raise ValueError("Expected command object")
    fields = {k: v for k, v in raw.items() if k not in UsdProduct.model_fields}
    if model is UsdRepaymentUpdated:
        msg = UsdRepaymentUpdated.model_validate(raw)
    else:
        msg = model.validate_python(fields) if model is OFFICER_MESSAGE else model.model_validate(fields)
    loan = deps.store.read(LOANS, msg.loan_id, msg.loan_id)
    if loan and not (is_usd(raw) and is_usd(loan)):
        raise ValueError("Command does not match loan product")
    return msg


def _account_flow(flow):
    try:
        return _USD_TRANSACTIONS.validate_python(flow)
    except ValidationError:
        pass
    raise ValueError("invalid_account_flow")


def _fetch_account_flow(deps, token, terms):
    try:
        return deps.mock.fetch("flow", token, terms)
    except Exception:
        pass  # Transport and validation errors can contain the rejected body.
    raise ValueError("account_flow_unavailable")


def _stored_flow(deps: Deps, consent_id: str) -> list[UsdTransaction]:
    flow = deps.raw.get_json(raw_container(consent_id), "flow.json")
    if flow is None:
        raise RuntimeError(f"사후 흐름 없음: {consent_id}")
    return _account_flow(flow)


def _mask_and_flow(deps: Deps, loan: dict[str, Any]) -> tuple[UsdProfile, list[UsdTransaction], Any]:
    """심사 프로필, 승인된 상환 플랜 변경(plan_history)을 덧씌운 사후 흐름, 가명화기(원본 흐름으로 만든다)."""
    profile = UsdProfile.model_validate(
        deps.raw.get_json(raw_container(loan["underwriting_consent_id"]), "profile.json")
    )
    txns = _stored_flow(deps, loan["monitoring"]["consent_id"])
    history = (loan.get("repayment") or {}).get("plan_history") or []
    return profile, apply_plan(txns, history, loan_id=loan["id"]), build_pseudonymizer(deps.pseudonym_key, profile, txns).mask


def _collect_pg_flow(
    deps: Deps, token: str, terms: dict[str, Any], consent_id: str, loan_id: str
) -> UsdPgFlow | None:
    """사후 PG 원장을 받아 원본 그대로 저장한다. 받지 못하면 경고만 남기고 계좌 데이터만으로 재생한다.
    받았지만 형식이 틀리면 재생을 멈춘다."""
    try:
        raw = deps.mock.fetch("pg_flow", token, terms)
        pg = UsdPgFlow.model_validate(raw)
    except Exception as e:
        if not isinstance(e, ValidationError):
            _drop_if_consent_ended(deps, consent_id, raw_container(consent_id))
            log.warning("Optional PG flow unavailable: %s %s", loan_id, type(e).__name__)
            return None
    else:
        put_consent_raw(deps, consent_id, "pg_flow.json", raw)
        return pg
    # Raise outside the handler: validation errors contain raw values, even in their exception chain.
    raise ValueError("invalid_usd_pg_flow")


def _collect_market_flow(
    deps: Deps, token: str, terms: dict[str, Any], consent_id: str, loan_id: str
) -> UsdMarketFlow | None:
    """사후 마켓 흐름(선택 입력)을 받아 원본 그대로 저장한다. 실패해도 경고만 남기고 재생을 계속한다."""
    try:
        raw = deps.mock.fetch("market_flow", token, terms)
        market = UsdMarketFlow.model_validate(raw)
    except Exception as e:
        _drop_if_consent_ended(deps, consent_id, raw_container(consent_id))
        log.warning("Optional market flow unavailable: %s %s", loan_id, type(e).__name__)
        return None
    put_consent_raw(deps, consent_id, "market_flow.json", raw)
    return market


def _market(deps: Deps, mon: dict[str, Any]) -> UsdMarketFlow | None:
    """이번 재생이 받은 마켓 흐름을 읽는다. 받지 못했거나(missing) 없거나 형식이 틀리면 None. 경고는 재생마다 한 번만 남긴다."""
    missing = mon.get("market") == "missing"  # 지난 재생이 같은 컨테이너에 남긴 파일을 쓰지 않는다
    raw = None if missing else deps.raw.get_json(raw_container(mon["consent_id"]), "market_flow.json")
    market = None
    if raw is not None:
        try:
            market = UsdMarketFlow.model_validate(raw)
        except ValidationError:
            pass
    if market is None and not mon.get("market_missing_logged"):
        mon["market_missing_logged"] = True
        log.warning("저장된 마켓 흐름 없음 또는 형식이 올바르지 않음: %s", mon["consent_id"])
    return market


def _reissue_monitoring_token(deps: Deps, consent_id: str) -> dict[str, Any] | None:
    """심사 동의로 사후 감시 범위 토큰을 다시 받는다. 철회·만료(401)는 ConsentEnded,
    제공기관이 동의를 모르면(404, 재시도해도 같다) None. 그 밖의 오류는 그대로 던져 큐가 재시도한다."""
    try:
        return deps.mock.reissue_token(consent_id, list(USD_MONITORING_SCOPES))
    except SourceError as e:
        if e.status == 401:
            raise ConsentEnded(consent_id) from e
        if e.status == 404:
            return None
        raise


def start_replay(deps: Deps, loan_id: str, *, command_id: str | None = None) -> dict[str, Any] | None:
    loan = deps.store.read(LOANS, loan_id, loan_id)
    if loan is None:
        log.warning("모니터링 대상 대출 없음: %s", loan_id)
        return None
    if replay_in_progress(loan.get("monitoring"), deps.clock()):
        log.warning("재생 진행 중이라 새 재생 요청 무시: %s", loan_id)
        return None
    if replay_held(loan.get("monitoring")):
        log.warning("대기 항목으로 멈춘 재생이 있어 새 재생 요청 무시: %s", loan_id)
        return None
    if not is_usd(loan):
        log.warning("USD 상품이 아닌 대출이라 재생 요청 무시: %s", loan_id)
        return None
    require_product(loan)
    mon = loan.get("monitoring") or {}
    if mon.get("status") == "completed":
        original = mon.get("start_command_id") == command_id
        if mon.get("payoff_pending"):
            if original and not mon.get("resume_commands"):
                _settle_command_payoff(deps, loan_id, mon["replay_id"])
            return None
        if command_id and original:
            return None
    if loan.get("repaid_at"):
        log.warning("상환 완료된 대출이라 재생할 수 없음 ref=%s", _log_ref(loan_id))
        return None
    consent_id = loan["underwriting_consent_id"]  # 사후 감시도 심사 동의를 쓴다(범위를 좁힌 토큰만 다시 받는다).
    ended = _underwriting_consent_ended(deps, loan)
    if ended:
        log.warning("심사 동의가 끝나 재생할 수 없음: %s (%s)", loan_id, ended)
        return None
    # 토큰·흐름 조회보다 먼저 대출 문서를 etag로 선점한다. 더블 클릭으로 큐 메시지가 두 번 오면 둘 다 위 확인을 통과하므로
    # (아직 아무도 문서에 쓰지 않았다) 선점에 진 쪽은 토큰을 받지 않고 물러난다.
    now, replay_id = deps.clock().isoformat(), f"rp-{uuid4().hex[:10]}"
    loan["monitoring"] = {
        "replay_id": replay_id,
        "start_command_id": command_id,
        "consent_id": None,
        "flow_start": None,
        "started_at": now,
        "mode": "servicebus" if deps.events is not None else "inline",
        "status": "replaying",
        "processed_week": 0,
        "seen_triggers": [],
        "overrides": {},
        "weeks": [],
        "alert_ids": [],
        "error": None,
        "paused_week": None,
        "pause_case_id": None,
        "holds": [],
        "case_ids": [],
        "resumed_at": [],
        "stopped_at": None,
        "pg": "missing",
        "ledger_baseline": None,
        "alert_severities": [],
        "escalation": {"stage1": None, "stage2": None, "stage3": None},
        # 사건·단계 감시 상태(incident.py). 재생마다 새로 시작한다.
        "watch": new_watch(),
    }
    loan["updated_at"] = now
    if not deps.store.replace(LOANS, loan, loan.get("_etag")):
        log.warning("동시 재생 요청 무시: %s", loan_id)
        return None

    def save(**changes: Any) -> bool:
        """선점 뒤 쓰기. 이 재생 필드만 etag로 바꿔 그사이 다른 쓰기를 덮지 않는다. 다른 재생이 선점했으면 쓰지 않는다."""
        def mutate(stored: dict[str, Any]) -> bool | None:
            if (stored.get("monitoring") or {}).get("replay_id") != replay_id:
                return False
            stored.update(changes)
            return None

        stored = update_doc(deps.store, LOANS, loan_id, loan_id, mutate)
        return bool(stored) and (stored.get("monitoring") or {}).get("replay_id") == replay_id

    try:
        grant = _reissue_monitoring_token(deps, consent_id)
        if grant is None:
            log.warning("심사 동의로 토큰을 재발급할 수 없어 재생하지 않음(새 신청 필요): %s", loan_id)
            loan["monitoring"].update(status="failed", error="consent_reissue_unavailable")
            save(monitoring=loan["monitoring"], updated_at=deps.clock().isoformat())
            return None
        if not is_usd(grant):
            raise ValueError("Reissued consent product mismatch")
        terms = {"loan_id": loan_id, "amount_cents": loan["amount_cents"], "tenor_months": loan["tenor_months"],
                 "installment_cents": loan["amount_cents"] // loan["tenor_months"]}
        flow = _fetch_account_flow(deps, grant["token"], terms)
        txns = _account_flow(flow)
        if not txns:
            raise RuntimeError(f"사후 흐름이 비어 있다: {loan_id}")
        credits = [t.amount_cents for t in txns if t.loan_id and t.txn_type_code == "TRANSFER_IN"]
        if credits != [loan["amount_cents"]] or any(t.loan_id not in (None, loan_id) for t in txns):
            raise ValueError("Source flow does not match the approved loan")
        put_consent_raw(deps, consent_id, "flow.json", flow)
        flow_start = min(t.booked_on for t in txns)
        pg = _collect_pg_flow(deps, grant["token"], terms, consent_id, loan_id)
        market = _collect_market_flow(deps, grant["token"], terms, consent_id, loan_id)
        loan["monitoring"].update(
            consent_id=consent_id,
            flow_start=flow_start.isoformat(),
            pg="ok" if pg is not None else "missing",
            ledger_baseline=None,
            market="ok" if market is not None else "missing",
        )
        # 재생마다 원장을 새로 만든다(이전 재생의 납부·미납 판정을 지운다). 상환액은 Mock에 넘긴 값과 같아야 한다.
        loan["repayment"] = usd_schedule(flow_start, loan["amount_cents"], loan["tenor_months"])
        if not save(monitoring=loan["monitoring"], repayment=loan["repayment"], updated_at=deps.clock().isoformat()):
            log.warning("재생 시작 중 다른 재생이 선점함: %s %s", loan_id, replay_id)
            return None
    except ConsentEnded:
        loan["monitoring"].update(status="stopped", consent_id=consent_id, error="monitoring_consent_ended",
                                  stopped_at=deps.clock().isoformat())
        save(monitoring=loan["monitoring"], updated_at=loan["monitoring"]["stopped_at"])
        return None
    except Exception as e:
        # 선점한 문서가 replaying으로 남으면 30분(REPLAY_GUARD) 동안 콘솔·큐가 막힌다. 실패를 기록하고 원래 예외를 다시 던진다
        # (이 단계는 LLM을 쓰지 않아 큐 재시도가 싸고, 일시 오류는 재시도로 복구된다).
        log.exception("재생 시작 실패: %s %s", loan_id, replay_id)
        loan["monitoring"].update(status="failed", error=f"{type(e).__name__}: {e}"[:300])
        save(monitoring=loan["monitoring"], updated_at=deps.clock().isoformat())
        raise
    return {"loan_id": loan_id, "replay_id": replay_id, "mode": loan["monitoring"]["mode"]}

def handle_replay(deps: Deps, body: str, *, command_id: str | None = None) -> dict[str, Any] | None:
    try:
        req = _command(deps, body, ReplayRequest)
    except ValueError:
        log.warning("Invalid replay request")
        return None
    if req.action == "stop":
        return stop_replay(deps, req.loan_id, req.replay_id)  # type: ignore[arg-type]
    if req.action == "resume":
        resumed = resume_replay(deps, req.loan_id, req.replay_id, command_id or uuid4().hex, req.paused_week)  # type: ignore[arg-type]
        if resumed is not None and resumed["from_week"] <= WEEKS:
            _run_weeks(deps, req.loan_id, resumed["replay_id"], resumed["from_week"])
        return resumed
    started = start_replay(deps, req.loan_id, command_id=command_id)
    if started is not None:
        _run_weeks(deps, req.loan_id, started["replay_id"], 1)
    return started


def _held_loan(deps: Deps, loan_id: str, replay_id: str, status: str) -> dict[str, Any] | None:
    loan = deps.store.read(LOANS, loan_id, loan_id)
    mon = (loan or {}).get("monitoring") or {}
    if mon.get("replay_id") != replay_id or mon.get("status") != status:
        log.warning("%s 상태의 재생이 아니라 요청 무시: %s %s (%s)", status, loan_id, replay_id, mon.get("status"))
        return None
    return loan


def _consent_ended(deps: Deps, cid: str | None, *, require_grant: bool = False) -> str | None:
    consent = deps.store.read("consents", cid, cid) if cid else None
    status = (consent or {}).get("status")
    if require_grant and status != "granted" and status not in ENDED_CONSENT:
        raise RuntimeError("Cannot verify replay consent")
    return status if status in ENDED_CONSENT else None


def _underwriting_consent_ended(deps: Deps, loan: dict[str, Any]) -> str | None:
    """사후 탐지는 심사 동의로 받은 프로필(가명화 키)이 필요하다. 동의가 끝나면 원천 데이터가 없다."""
    return _consent_ended(deps, loan["underwriting_consent_id"])


def _resume_blocker(deps: Deps, loan: dict[str, Any], *, require_grant: bool = False) -> str | None:
    """재개하면 남은 주차가 읽을 원천(심사 프로필·사후 flow.json)이 동의 종료로 지워졌는지."""
    if ended := _consent_ended(deps, loan["underwriting_consent_id"], require_grant=require_grant):
        return f"심사 동의가 끝나({ended}) 재생을 이어갈 수 없습니다."
    if ended := _consent_ended(deps, loan["monitoring"].get("consent_id"), require_grant=require_grant):
        return f"사후 동의가 끝나({ended}) 재생을 이어갈 수 없습니다."
    return None


def _log_ref(identifier: str) -> str:
    return hashlib.sha256(identifier.encode()).hexdigest()[:12]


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


def _settle_command_payoff(deps: Deps, loan_id: str, replay_id: str) -> None:
    """주차를 재생하지 않고 남은 정산 단계만 다시 처리한다."""
    try:
        _settle_payoff(deps, loan_id, replay_id)
    except Conflict as exc:
        log.error("상환 완료 정산 실패 ref=%s reason=%s", _log_ref(loan_id), type(exc).__name__)


def resume_replay(deps: Deps, loan_id: str, replay_id: str, command_id: str,
                  paused_week: int | None) -> dict[str, Any] | None:
    """Accept once per pause; only the original delivery can recover its pending week or payoff."""
    from_week = None
    retry_payoff = False

    def accept(loan: dict) -> bool | None:
        nonlocal from_week, retry_payoff
        from_week = None  # Re-evaluate after every ETag conflict.
        retry_payoff = False
        mon = loan.get("monitoring") or {}
        if mon.get("replay_id") != replay_id or paused_week is not None and mon.get("paused_week") != paused_week:
            return False
        if mon.get("status") == "completed" and mon.get("payoff_pending"):
            commands = mon.get("resume_commands") or []
            retry_payoff = bool(commands) and commands[-1] == command_id
            return False
        pending = mon.get("pending_resume") or {}
        if mon.get("status") == "replaying" and pending.get("command_id") == command_id:
            if mon["processed_week"] + 1 == pending["week"]:
                if deps.events is None:
                    raise RuntimeError("Pending resume requires Service Bus")
                from_week = pending["week"]
            return False
        if mon.get("status") != "awaiting_resume" or command_id in mon.get("resume_commands", []):
            return False
        now = deps.clock().isoformat()
        loan["updated_at"] = now
        if blocker := _resume_blocker(deps, loan):
            mon.update(status="stopped", stopped_at=now, error=blocker)
            return
        from_week = mon["paused_week"] + 1
        mon.update(status="replaying", started_at=now, resumed_at=[*mon.get("resumed_at", []), now])
        if from_week > WEEKS:
            _complete_replay(loan)
        mon.setdefault("resume_commands", []).append(command_id)
        if deps.events is not None and from_week <= WEEKS:
            mon["pending_resume"] = {"command_id": command_id, "week": from_week}

    loan = update_doc(deps.store, LOANS, loan_id, loan_id, accept)
    if loan and (retry_payoff or from_week is not None and loan["monitoring"]["status"] == "completed"):
        _settle_command_payoff(deps, loan_id, replay_id)
    if from_week is None or loan is None:
        return None
    return {"loan_id": loan_id, "replay_id": replay_id, "mode": loan["monitoring"]["mode"], "from_week": from_week}


def stop_replay(deps: Deps, loan_id: str, replay_id: str) -> dict[str, Any] | None:
    loan = _held_loan(deps, loan_id, replay_id, "awaiting_resume")
    if loan is None:
        return None
    now = deps.clock().isoformat()
    loan["monitoring"].update(status="stopped", stopped_at=now)
    loan["updated_at"] = now
    if not deps.store.replace(LOANS, loan, loan.get("_etag")):
        log.warning("동시 종료 요청 무시: %s", loan_id)
        return None
    return {"loan_id": loan_id, "replay_id": replay_id, "status": "stopped"}


def _publish_week(deps: Deps, loan_id: str, replay_id: str, week: int) -> None:
    loan = deps.store.read(LOANS, loan_id, loan_id)
    if week > 1:
        mon = (loan or {}).get("monitoring") or {}
        if (mon.get("replay_id") != replay_id or mon.get("status") != "replaying"
                or mon.get("processed_week") != week - 1):
            return
        if _resume_blocker(deps, loan, require_grant=True):
            _stop_withdrawn_replay(deps, loan_id, replay_id)
            return
    message = FlowUpdated(type=TOPIC_FLOW, loan_id=loan_id, replay_id=replay_id, week=week)
    deps.events.publish(  # type: ignore[union-attr]
        TOPIC_FLOW, {**message.model_dump(mode="json"), **_meta(loan)},
        f"{TOPIC_FLOW}:{loan_id}:{replay_id}:{week}", session_id=loan_id
    )


def _run_weeks(deps: Deps, loan_id: str, replay_id: str, first_week: int) -> None:
    """Service Bus면 첫 주차만 발행하고 이후는 주차·추심 핸들러가 _after_week로 잇는다."""
    if deps.events is not None:
        _publish_week(deps, loan_id, replay_id, first_week)
        return
    # Service Bus가 꺼진 동안: 같은 판단(_after_week)으로 주차 순서대로 직접 한다(데모 비용 절감 모드).
    try:
        for week in range(first_week, WEEKS + 1):
            began = time.monotonic()
            entry = process_week(deps, loan_id, replay_id, week)
            ids = _week_cases(entry or {})
            for case_id in ids:
                run_collections(deps, loan_id, case_id)
            # 빠른 주차(에이전트 호출 없음)가 한꺼번에 끝나지 않게 쉰다. 쉬는 사이 멈춤 요청은 _after_week가 본다.
            if week < WEEKS and (rest := deps.week_pace_seconds - (time.monotonic() - began)) > 0:
                deps.sleep(rest)
            if _after_week(deps, loan_id, replay_id, week, ids[0] if ids else None) != "next":
                break
    except PayoffCheckpointFailed:
        raise
    except Exception as exc:  # noqa: BLE001 - 큐 재시도는 26주를 처음부터 다시 돌린다(LLM 비용). 실패를 기록하고 콘솔에서 다시 시작한다
        e = exc  # 중첩 함수 mark가 참조할 일반 지역 변수(except 대상 이름은 블록 끝에서 지워진다)
        outcome = None

        def mark(loan: dict[str, Any]) -> bool | None:
            # 다시 읽은 뒤 끼어든 쓰기(고객 끄기 등)를 덮지 않게 etag로 쓴다. 충돌하면 update_doc가 다시 읽고 다시 판단한다.
            nonlocal outcome
            outcome = None
            mon = loan.get("monitoring") or {}
            if mon.get("replay_id") != replay_id:
                return False
            if mon.get("status") == "completed":
                outcome = "completed"
                return False
            loan["updated_at"] = deps.clock().isoformat()
            if isinstance(e, ConsentEnded):
                mon.update(status="stopped", error="monitoring_consent_ended", stopped_at=loan["updated_at"])
            else:
                mon.update(status="failed", error=f"{type(e).__name__}: {e}"[:300])
            outcome = "recorded"

        try:
            update_doc(deps.store, LOANS, loan_id, loan_id, mark)
        except Conflict:
            log.warning("동시 수정이 이어져 인라인 재생 실패를 기록하지 못함: %s %s", loan_id, replay_id)
        if outcome == "completed":
            # 완료 뒤 부수 작업(상환 완료 정산)의 실패는 재생 결과를 바꾸지 않는다.
            log.error("완료된 재생의 후속 처리 실패 ref=%s reason=%s", _log_ref(loan_id), type(exc).__name__)
        elif outcome == "recorded" and not isinstance(e, ConsentEnded):
            log.exception("인라인 재생 실패: %s %s", loan_id, replay_id)


WRITE_ATTEMPTS = 3  # 동시 수정(etag 불일치) 때 다시 읽고 판단하는 횟수


def _week_cases(entry: dict[str, Any]) -> list[str]:
    return entry.get("case_ids") or ([entry["case_id"]] if entry.get("case_id") else [])


def _case_holds(loan: dict[str, Any], cases: list[dict[str, Any] | None]) -> list[str]:
    pending = {h for case in cases or [None] for h in pending_holds(loan, case)}
    return [h for h in HOLD_ORDER if h in pending]


def _after_week(deps: Deps, loan_id: str, replay_id: str, week: int, case_id: str | None) -> str:
    """주차 처리 뒤 next/paused/done 또는 다른 회차의 추심 처리를 기다리는 waiting을 정한다.

    지난 주차·지난 재생의 중복 메시지는 processed_week가 이미 앞서 있어 "done"이 된다(다음 주차를 두 번 내지 않는다).
    """
    for _ in range(WRITE_ATTEMPTS):
        loan = deps.store.read(LOANS, loan_id, loan_id)
        mon = (loan or {}).get("monitoring")
        if not mon or mon["replay_id"] != replay_id or mon["processed_week"] != week:
            return "done"
        if mon["status"] in REPLAY_HELD:
            return "paused"
        if mon["status"] != "replaying":
            if mon["status"] == "completed":
                _settle_payoff(deps, loan_id, replay_id)
            return "done"
        ids = _week_cases(mon["weeks"][-1]) or ([case_id] if case_id else [])
        cases = [deps.store.read(ALERTS, cid, loan_id) for cid in ids]
        if any(c and c.get("status") == "open" for c in cases):
            return "waiting"  # Other repayment.updated deliveries for this week have not finished.
        holds = _case_holds(loan, cases)
        if not holds:
            if week == WEEKS:
                loan["updated_at"] = deps.clock().isoformat()
                _complete_replay(loan)
                if deps.store.replace(LOANS, loan, loan.get("_etag")):
                    _settle_payoff(deps, loan_id, replay_id)
                    return "done"
                continue
            return "next"
        mon.update(status=held_status(holds), paused_week=week, pause_case_id=ids[0] if ids else None,
                   pause_case_ids=ids if len(ids) > 1 else [], holds=holds)
        loan["updated_at"] = deps.clock().isoformat()  # type: ignore[index]
        if deps.store.replace(LOANS, loan, loan.get("_etag")):  # type: ignore[union-attr]
            # 대기 항목을 읽은 뒤 멈춤을 쓰기 전에 결정이 끝났으면 결정 쪽은 멈춤을 못 봤다. 여기서 다시 계산한다.
            _refresh_hold(deps, loan_id)
            return "paused"
    log.warning("동시 수정이 이어져 멈춤을 기록하지 못함: %s 주차 %s", loan_id, week)
    return "done"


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


def _continue(deps: Deps, loan_id: str, replay_id: str, week: int, case_id: str | None) -> None:
    if _after_week(deps, loan_id, replay_id, week, case_id) == "next":
        _publish_week(deps, loan_id, replay_id, week + 1)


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
    except Conflict:
        # 전송 대기는 이미 기록됐다. repaid_at 경합만으로 재개 명령을 다시 처리하지 않는다.
        def clear_pending(doc: dict) -> bool | None:
            mon = doc.get("monitoring") or {}
            if mon.get("replay_id") != replay_id or mon.get("payoff_pending") != "repaid_at":
                return False
            del mon["payoff_pending"]

        try:
            update_doc(deps.store, LOANS, loan_id, loan_id, clear_pending)
        except Exception as exc:
            log.warning("상환 완료 정산 대기 해제 실패 ref=%s reason=%s", _log_ref(loan_id), type(exc).__name__)
            raise PayoffCheckpointFailed("Payoff cleanup failed") from None
        raise
    except Exception as exc:
        log.warning("상환 완료 정산 기록 실패 ref=%s reason=%s", _log_ref(loan_id), type(exc).__name__)
        raise PayoffCheckpointFailed("Payoff write failed") from None
    return settled


def process_week(deps: Deps, loan_id: str, replay_id: str, week: int) -> dict[str, Any] | None:
    loan = deps.store.read(LOANS, loan_id, loan_id)
    mon = (loan or {}).get("monitoring")
    if not mon or mon["replay_id"] != replay_id:
        log.info("지난 재생의 주차 메시지 무시: %s %s", loan_id, replay_id)
        return None
    if mon["status"] != "replaying":
        log.info("재생 중이 아니라 주차 메시지 무시: %s %s (%s)", loan_id, replay_id, mon["status"])
        return None
    if week <= mon["processed_week"]:
        return None
    if week != mon["processed_week"] + 1:
        raise OutOfOrder(f"{loan_id} {week}주차 앞 주차 미처리({mon['processed_week']})")
    base_repayment = deepcopy(loan.get("repayment"))  # 저장 충돌 때 이번 주차가 바꾼 상환 원장 키만 다시 얹는다

    try:
        _, txns, mask = _mask_and_flow(deps, loan)
    except AmbiguousScheduledDebit as exc:
        mon.update(status="failed", error=str(exc))
        loan["updated_at"] = deps.clock().isoformat()
        if not deps.store.replace(LOANS, loan, loan.get("_etag")):
            raise RuntimeError(f"재생 중단 기록 충돌: {replay_id}") from exc
        return None
    start = date.fromisoformat(mon["flow_start"])
    lo, hi = week_window(start, week)
    visible = [t for t in txns if t.booked_on <= hi]
    due_amounts = _due_list(loan)
    # 재생은 모두 같은 심사 동의 컨테이너에 쓴다. 이번 재생에서 받지 못했으면(missing) 지난 재생 파일을 읽지 않는다.
    raw = None if mon.get("pg") == "missing" else deps.raw.get_json(raw_container(mon["consent_id"]), "pg_flow.json")
    pg = UsdPgFlow.model_validate(raw) if raw is not None else None
    market = _market(deps, mon)
    obs = observe_usd(loan, visible, pg, week, due_amounts, market=market)
    rows, triggers, candidates, _, proj = obs[:5]
    pg_weeks = [{k: r[k] for k in ("week", "order_gross_cents", "returns_cents", "held_cents", "deductions_cents",
                                   "settle_net_cents") if k in r} for r in rows] if pg else None
    new = [t for t in triggers if t not in mon["seen_triggers"]]
    entry: dict[str, Any] = {
        "week": week,
        "row": rows[-1],
        "triggers": triggers,
        "new_triggers": new,
        "candidates": [c.to_dict() for c in candidates],
        "classification": None,
        "projection": proj,
        "investigation": None,
        "alert_id": None,
        "repayment": None,
        "case_id": None,
        "bank_only_triggers": list(obs.bank_only),
        "explained": obs.explained,
        "basis": obs.basis,
    }
    mon["seen_triggers"].extend(new)
    _watch_usd_week(deps, loan, loan_id, replay_id, week, entry, obs, market, visible, mask, pg_weeks, hi, pg)
    _repayment_week(deps, loan_id, replay_id, loan, visible, lo, hi, week, entry)
    mon["processed_week"] = week
    if (mon.get("pending_resume") or {}).get("week") == week:
        mon.pop("pending_resume")
    mon["weeks"].append(entry)
    loan["updated_at"] = deps.clock().isoformat()
    if week == WEEKS and not (_week_cases(entry) or pending_holds(loan, None)):
        _complete_replay(loan)
    if not _commit_week(deps, loan_id, replay_id, week, loan, base_repayment):
        return None
    if deps.events is not None:
        if entry["alert_id"]:
            _publish_alert(deps, loan_id, entry["alert_id"])
    if mon["status"] == "completed":
        _settle_payoff(deps, loan_id, replay_id)
    return entry


def _commit_week(deps: Deps, loan_id: str, replay_id: str, week: int, loan: dict[str, Any],
                 base_repayment: dict[str, Any] | None) -> bool:
    """주차 결과를 처음 읽은 etag로 저장한다. 조사(LLM)·연락 사이에 다른 쓰기가 끼어들었으면 다시 읽어 판단한다.

    - 같은 주차를 다른 인스턴스가 먼저 저장했거나(세션 잠금 만료 뒤 재전달) 재생이 멈췄·바뀌었으면 결과를 버리고 False.
      경보·추심 건·연락은 재시도와 같은 ID·ref로 썼으므로 저장된 쪽과 겹치지 않는다.
    - 아니면 _merge_week로 이번 주차가 쓰는 필드만 새 문서에 얹어 다시 시도한다(WRITE_ATTEMPTS번).
    """
    doc = loan
    for _ in range(WRITE_ATTEMPTS):
        if deps.store.replace(LOANS, doc, doc.get("_etag")):
            return True
        fresh = deps.store.read(LOANS, loan_id, loan_id)
        mon = (fresh or {}).get("monitoring") or {}
        if mon.get("replay_id") != replay_id or mon.get("status") != "replaying":
            log.info("주차 처리 중 재생이 바뀌어 결과를 버림: %s %s 주차 %s (%s)", loan_id, replay_id, week, mon.get("status"))
            return False
        if mon.get("processed_week") != week - 1:
            log.info("다른 처리가 이미 저장한 주차라 결과를 버림: %s %s 주차 %s (저장된 주차 %s)",
                     loan_id, replay_id, week, mon.get("processed_week"))
            return False
        doc = _merge_week(fresh, loan, base_repayment)  # type: ignore[arg-type]
    raise RuntimeError(f"동시 수정이 이어져 주차 결과를 기록하지 못함: {loan_id} 주차 {week}")


def _merge_week(fresh: dict[str, Any], ours: dict[str, Any], base_repayment: dict[str, Any] | None) -> dict[str, Any]:
    """저장소의 새 문서에 주차 처리가 쓰는 필드만 얹는다.

    주차 처리 몫: monitoring 전체(같은 재생·같은 주차 앞이면 다른 핸들러는 쓰지 않는다)와 updated_at, repayment 안에서
    이번 주차가 바꾼 키(schedule 안내·납부·미납, 2단계 offer, 자동 조정 plan_history). 나머지(auto_adjust 끄기,
    결정 핸들러의 plan_change·offer 응답, repaid_at 등)는 저장소 값을 따른다.
    """
    doc = {**fresh, "monitoring": ours["monitoring"], "updated_at": ours["updated_at"]}
    led, base = ours.get("repayment"), base_repayment or {}
    if led is not None and led != base_repayment:
        merged = dict(fresh.get("repayment") or {})
        for key in set(led) | set(base):
            if led.get(key) != base.get(key):
                if key in led:
                    merged[key] = led[key]
                else:
                    merged.pop(key, None)
        doc["repayment"] = merged
    return doc


JOURNAL_LINES = 6  # 조사 에이전트에 주는 최근 사건 일지 줄 수(evals.usd_scenes와 같다)


def _watch_usd_week(
    deps: Deps,
    loan: dict[str, Any],
    loan_id: str,
    replay_id: str,
    week: int,
    entry: dict[str, Any],
    obs: UsdObservation,
    market: UsdMarketFlow | None,
    visible: list[UsdTransaction],
    mask: Callable[[str], str],
    pg_weeks: list[dict[str, Any]] | None,
    hi: date,
    pg: UsdPgFlow | None,
) -> None:
    """USD 주간 감시(스펙 §5.4): 신호 → 사건·단계(incident.py) → 단계가 오르면 경보 문서, 원인이 바뀌면 같은 문서 갱신
    → 높음이면 에스컬레이션. 관찰·해소 주는 경보·연락을 만들지 않는다.

    사건 상태는 이번 호출이 읽은 대출 문서(mon["watch"])에서만 바뀌고 process_week 끝에 함께 저장된다. 저장이 실패하면
    다음 시도가 저장소에서 다시 읽으므로 같은 주가 사건 상태에 두 번 들어가지 않는다.
    """
    mon = loan["monitoring"]
    # 이 브랜치 이전에 시작한 USD 재생 문서에는 watch가 없다. 이어 처리하는 주부터 새로 시작한다(앞 주차는 채우지 않는다).
    # 이 문서가 process_week 끝에 저장될 때 함께 남는다.
    if mon.get("watch") is None:
        mon["watch"] = new_watch()

    def investigate(base: str | None) -> EwResult:
        return _investigate_usd_week(deps, loan, loan_id, replay_id, week, obs, visible, mask, pg_weeks, base)

    journal, result = watch_week(
        mon["watch"], list(obs.signals), week=week, replay_id=replay_id,
        high_recheck=not isinstance(mon["escalation"].get("stage2"), dict),
        explained=bool(obs.explained), market=market is not None, investigate=investigate,
    )
    incident = mon["watch"]["open"]
    if result is not None:
        entry["investigation"] = {"decision": result.decision, "reason": result.reason, "record": result.record}
    if journal["stage_up"] and result is not None and result.alert is not None:
        alert_id = f"ew-{replay_id}-w{week:02d}"
        if result.agent != "stored":  # 재시도: 앞선 시도가 쓴 문서(진행 상태 포함)를 그대로 둔다
            deps.store.upsert(ALERTS, {
                "id": alert_id,
                **result.alert.model_dump(mode="json"),
                "incident_id": incident["id"],
                "replay_id": replay_id,
                "status": "open",
                "created_at": deps.clock().isoformat(),
                "collections": None,
                "restructure": None,
                "event_error": None,
            })
        incident["alert_id"] = alert_id
        mon["alert_ids"].append(alert_id)
        entry["alert_id"] = alert_id
        journal.update(alert_id=alert_id, alert_action="created")
    elif (result is not None and result.alert is not None and result.agent != "stored"
          and incident is not None and incident.get("alert_id")):
        if _update_alert_causes(deps, loan_id, incident["alert_id"], result.alert):
            journal.update(alert_id=incident["alert_id"], alert_action="updated")
    entry["watch"] = journal
    if journal["stage"] == "high":
        _escalate(deps, loan_id, replay_id, loan, incident["alert_id"], mon["watch"]["stages"], entry["row"], hi,
                  week, pg)


def _investigate_usd_week(
    deps: Deps,
    loan: dict[str, Any],
    loan_id: str,
    replay_id: str,
    week: int,
    obs: UsdObservation,
    visible: list[UsdTransaction],
    mask: Callable[[str], str],
    pg_weeks: list[dict[str, Any]] | None,
    base: str | None,
) -> EwResult:
    """이번 주 USD 단계 조사. 이번 주 경보 문서가 이미 있으면(재시도) 부르지 않고 저장된 경보로 결과를 만든다.
    문맥 필드는 evals.usd_scenes의 오프라인 재생과 같게 만든다."""
    mon = loan["monitoring"]
    alert_id = f"ew-{replay_id}-w{week:02d}"
    if (stored := deps.store.read(ALERTS, alert_id, loan_id)) is not None:
        return EwResult(stored, "alert", "existing_alert", {}, [], stage=stored["severity"], agent="stored",
                        why_now=stored.get("why_now"), outlook=stored.get("outlook"),
                        adjust_reason=stored.get("adjust_reason"))
    incident = mon["watch"]["open"]
    journal = [{**w["watch"], "week": w["week"], "called": w["investigation"] is not None}
               for w in mon["weeks"] if w.get("watch")][-JOURNAL_LINES:]
    product = require_product(loan)
    ctx = EwContext(
        alert_id=alert_id,
        loan_id=loan_id,
        week=week,
        start=date.fromisoformat(mon["flow_start"]),
        industry=loan["industry"],
        triggers=obs.triggers,
        rows=obs.rows,
        baseline=loan["baseline"],
        transactions=visible,
        categories=obs.cats,
        mask=mask,
        terms={**product.model_dump(), "amount_cents": loan["amount_cents"], "tenor_months": loan["tenor_months"]},
        candidates=obs.candidates,
        pg_weeks=pg_weeks,
        signals=obs.signals,
        base_stage=base,
        journal=journal,
        # 새 사건이면 incident.py가 이 주에 여는 사건의 ID
        incident_id=incident["id"] if incident else incident_id(replay_id, week),
    )
    return run_consent_agent(deps, mon["consent_id"], investigate_usd, ctx, model=deps.ew_model)


def _causes(alert: dict[str, Any]) -> set[str]:
    return {c for c in (alert.get("primary_cause"), *(alert.get("secondary_causes") or ())) if c}


def _update_alert_causes(deps: Deps, loan_id: str, alert_id: str, alert: Any) -> bool:
    """사건의 현재 경보 문서 원인을 같은 ID로 갱신한다(스펙 §5.4 원인 갱신). 원인 집합이 같으면 쓰지 않는다.
    alert.raised는 다시 발행하지 않는다. 갱신했으면 True."""
    fresh = alert.model_dump(mode="json")
    changed = False

    def mutate(doc: dict[str, Any]) -> bool | None:
        nonlocal changed
        changed = _causes(doc) != _causes(fresh)
        if not changed:
            return False
        doc.update({k: fresh.get(k) for k in ("primary_cause", "secondary_causes", "why_now", "outlook")})
        return None

    update_doc(deps.store, ALERTS, alert_id, loan_id, mutate)
    return changed


def _escalate(
    deps: Deps,
    loan_id: str,
    replay_id: str,
    loan: dict[str, Any],
    alert_id: str,
    history: list[str],
    row: dict[str, Any],
    hi: date,
    week: int,
    pg: UsdPgFlow | None,
) -> None:
    """단계 이력으로 조기경보 단계(스펙 §5)를 정해 자동 안내를 보낸다. 2단계가 나가면 셀프 상환 플랜 제안을 연다.
    자동 조정에 동의한(auto_adjust on) 대출의 2·3단계는 제안 대신 _auto_adjust가 이동·분할을 적용하고 통지한다.

    history는 사건 일지의 주별 단계다(이번 것 포함, 순서대로).
    다음 예정 회차가 없으면 보내지 않고 단계도 쓰지 않는다. 2단계에 유지 말고 고를 옵션이 없으면 보내지 않고
    skipped(no_options)로 남긴다. 같은 주차가 다시 오면(재시도) 같은 ref 연락을 다시 쓰지 않는다.
    """
    mon, led = loan["monitoring"], loan.get("repayment")
    escalation = mon.setdefault("escalation", {"stage1": None, "stage2": None, "stage3": None})
    # 주차 처음 읽은 뒤 조사(LLM) 사이에 저장된 끄기를 따른다(스펙: 다음 단계부터). 켜진 대출만 다시 읽는다.
    if auto_adjust_state(loan) == "on":
        _keep_stored_auto_adjust(deps, loan_id, loan)
    auto = auto_adjust_state(loan) == "on"
    stage = next_stage(history, escalation, auto_adjust=auto)
    if stage is None or not led:
        return
    upcoming = sorted(
        (s for s in led["schedule"] if s["status"] == "scheduled" and date.fromisoformat(s["due_on"]) > hi),
        key=lambda s: s["due_on"],
    )
    if not upcoming:
        return
    if auto and stage in AUTO_OPTION:
        _auto_adjust(deps, loan_id, replay_id, loan, alert_id, stage, upcoming, hi, week, pg)
        return
    options: list[dict[str, Any]] = []
    if stage == 2:
        # 이동·분할을 약속하는 링크라 고를 옵션이 없으면 보내지 않는다. 쓴 단계로 남겨 다시 시도하지 않는다.
        options = _plan_options(loan, hi, pg)
        if not any(o["option"] != "keep" for o in options):
            escalation["stage2"] = {"alert_id": alert_id, "on": hi.isoformat(), "status": "skipped", "reason": "no_options"}
            return
    item = upcoming[0]
    amount = item_amount(item, _installment(led))
    # 고객에게 음수 잔고나 상환액 이상의 잔고("부족")를 금액으로 보이지 않는다. 그때는 금액 없는 문구를 쓴다.
    balance = row.get("due_balance_cents")
    if balance is None or balance < 0 or balance >= amount:
        balance = None
    script_id, text = stage_message(
        stage, due_on=date.fromisoformat(item["due_on"]), amount=amount, balance=balance,
        link=plan_link(loan["applicant_id"]),
    )
    sent = _stage_contact(deps, loan_id, replay_id, stage, script_id, text, hi)
    escalation[f"stage{stage}"] = {
        "alert_id": alert_id, "on": hi.isoformat(), "status": sent["status"], "reason": sent["reason"],
    }
    if stage == 2 and sent["status"] == "sent":
        led["offer"] = {
            "offer_id": f"of-{replay_id}",
            "week": week,
            "sent_on": hi.isoformat(),
            "status": "open",
            "options": options,
            "choice": None,
            "responded_at": None,
        }


def _stage_contact(
    deps: Deps, loan_id: str, replay_id: str, stage: int, script_id: str, text: str, hi: date
) -> dict[str, Any]:
    """단계 안내 연락. 같은 ref 연락이 이미 있으면(재시도) 그것을 돌려주고, 없으면 자동 발송해 예약·저장한다."""
    ref = f"{replay_id}-s{stage}"
    contacts = _contacts_doc(deps, loan_id, replay_id)
    sent = next((c for c in contacts["contacts"] if c.get("ref") == ref and c.get("by") == "early_warning"), None)
    if sent is None:
        sent = auto_contact(ref, script_id, text, contacts["contacts"], hi)
        _reserve_contact(deps, loan_id, sent)
        contacts["contacts"].append(sent)
        _save_contacts(deps, contacts)
    return sent


def _auto_adjust(
    deps: Deps,
    loan_id: str,
    replay_id: str,
    loan: dict[str, Any],
    alert_id: str,
    stage: int,
    upcoming: list[dict[str, Any]],
    hi: date,
    week: int,
    pg: UsdPgFlow | None,
) -> None:
    """사전 동의 대출의 2단계(이동)·3단계(분할) 자동 적용(스펙 §5.3). 옵션 계산 → 흐름 미리 검증 → 통지 → 통지가
    sent일 때만 일정·변경 이력에 반영한다. 셀프 플랜 제안은 열지 않고 재생도 멈추지 않는다.

    같은 주차가 다시 오면 같은 ref 연락을 다시 쓰지 않고, change_id가 이미 이력에 있으면 다시 적용하지 않는다.
    """
    mon, led = loan["monitoring"], loan["repayment"]
    change_id = f"ac-{replay_id}-s{stage}"
    history = list(led.get("plan_history") or ())

    def record(status: str, reason: str | None, applied: bool = False) -> None:
        mon["escalation"][f"stage{stage}"] = {
            "alert_id": alert_id, "on": hi.isoformat(), "status": status, "reason": reason, "auto": True,
            "change_id": change_id if applied else None,
        }

    if any(h.get("change_id") == change_id for h in history):
        record("sent", None, applied=True)
        return
    # 이동은 남은 회차를 모두 옮기므로, 이미 옮긴 회차는 다시 나누지 않는다(스펙 §5.2).
    moved = {a["key"] for h in history if h.get("option") == "move" for a in h.get("after") or ()}
    if stage == 3 and item_key(upcoming[0]) in moved:
        record("skipped", "already_moved")
        return
    option = next((o for o in _plan_options(loan, hi, pg) if o["option"] == AUTO_OPTION[stage]), None)
    if option is None:
        record("skipped", "no_options")
        return
    change = {"change_id": change_id, **option}
    applied_from = date.fromisoformat(mon["flow_start"]) + timedelta(days=7 * week)
    entry = _history_entry(led, change, applied_from, officer_id=None, decided_at=deps.clock().isoformat(),
                           decided_by="auto", consent_terms_version=AUTO_ADJUST_TERMS_VERSION)
    history.append(entry)
    try:
        apply_plan(_stored_flow(deps, mon["consent_id"]), history, loan_id=loan_id)
    except AmbiguousScheduledDebit:
        record("skipped", "ambiguous_scheduled_debit")
        return
    script_id, text = auto_adjust_message(change["option"], before=entry["before"], after=entry["after"],
                                          link=plan_link(loan["applicant_id"]))
    sent = _stage_contact(deps, loan_id, replay_id, stage, script_id, text, hi)
    applied = sent["status"] == "sent"
    if applied:
        led["schedule"] = apply_change(led["schedule"], change)
        led["plan_history"] = history
    record(sent["status"], sent["reason"], applied=applied)


def _history_entry(
    led: dict[str, Any], change: Mapping[str, Any], applied_from: date, *, officer_id: str | None, decided_at: str,
    **extra: Any,
) -> dict[str, Any]:
    """plan_history 항목. before는 바뀌는 회차의 지금 날짜·금액, after는 새 회차다. extra는 뒤에 덧붙인다."""
    by_key = {item_key(s): s for s in led["schedule"]}
    key = "amount_cents"
    return {
        "change_id": change["change_id"],
        "option": change["option"],
        "applied_from": applied_from.isoformat(),
        "before": [{"key": k, "due_on": by_key[k]["due_on"], key: item_amount(by_key[k], _installment(led))}
                   for k in change["replaces"]],
        "after": [{"key": item_key(i), "due_on": i["due_on"], key: i[key]} for i in change["items"]],
        "officer_id": officer_id,
        "decided_at": decided_at,
        **extra,
    }


def _plan_options(loan: dict[str, Any], hi: date, pg: UsdPgFlow | None) -> list[dict[str, Any]]:
    """셀프 상환 플랜 옵션. 지급일은 이번 주 끝까지 공개된 것만 쓴다."""
    led, mon = loan["repayment"], loan["monitoring"]
    flow_end = date.fromisoformat(mon["flow_start"]) + timedelta(days=WEEKS * 7 - 1)
    payouts: list[date] = []
    if pg is not None:
        totals = {}
        for s in pg.settlements:
            if s.settled_on < date.fromisoformat(mon["flow_start"]):
                totals[s.platform_code] = totals.get(s.platform_code, 0) + s.net_cents
        platform = max(sorted(totals), key=totals.get) if totals else None
        payouts = sorted({s.settled_on for s in pg.settlements if s.platform_code == platform
                          and s.settled_on <= hi and s.net_cents > 0})
    return plan_options(
        led["schedule"], _installment(led), after=hi, flow_end=flow_end, payouts=payouts,
    )


def _due_list(loan: dict[str, Any]) -> dict[date, int] | None:
    """전망에서 뺄 예정 회차의 상환일별 금액(같은 날 회차는 합한다). 상환 원장이 없으면 None."""
    led = loan.get("repayment")
    if not led:
        return None
    out: dict[date, int] = {}
    for s in led["schedule"]:
        if s["status"] == "scheduled":
            d = date.fromisoformat(s["due_on"])
            out[d] = out.get(d, 0) + item_amount(s, _installment(led))
    return out


def _reminder_ref(replay_id: str, item: dict[str, Any]) -> str:
    """상환 안내 ref. 옮기거나 나눈 회차(from_due_on)는 키가 원래 회차와 겹칠 수 있어 따로 둔다(옛 날짜 안내를 다시 쓰지 않게)."""
    return f"{replay_id}-{item_key(item)}{'-m' if item.get('from_due_on') else ''}"


def _due_reminders(
    schedule: list[dict[str, Any]], ev: Any, lo: date, early_from: date | None
) -> tuple[list[tuple[str, date]], list[tuple[str, date]]]:
    """이번 주 (5일 전, 3일 전) 안내 [(키, 안내일)]. 플랜 변경으로 옮긴 회차는 안내일이 이미 공개된 주차로 지나갔으면
    이번 주 첫날에 늦게라도 보낸다(상환일까지). 5일 전 안내는 3일 전 안내일이 아직 오지 않았을 때만 늦게 보낸다."""
    due_of = {item_key(s): date.fromisoformat(s["due_on"]) for s in schedule}
    early = [(k, early_reminder_on(due_of[k])) for k in ev.early_reminders]
    regular = [(k, reminder_on(due_of[k])) for k in ev.reminders]
    for s in schedule:
        key, due = item_key(s), due_of[item_key(s)]
        if not s.get("from_due_on") or s["status"] != "scheduled" or due < lo:
            continue
        if s.get("reminded_on") is None and reminder_on(due) < lo:
            regular.append((key, lo))
        if (early_from is not None and early_from <= lo and s.get("early_reminded_on") is None
                and early_reminder_on(due) < lo < reminder_on(due)):
            early.append((key, lo))
    return early, regular


def _recorded(contacts: list[dict[str, Any]], contact: dict[str, Any]) -> bool:
    return any(c.get("ref") == contact["ref"] and c.get("by") == contact["by"] for c in contacts)


def _adjust_case(deps: Deps, loan_id: str, case_id: str, balance: int) -> bool:
    """Keep decided history. Retire an unsent quote before exposing a new balance."""
    for _ in range(WRITE_ATTEMPTS):
        doc = deps.store.read(ALERTS, case_id, loan_id)
        if doc is None:
            raise RuntimeError(f"추심 건 없음: {case_id}")
        proposal = doc.get("proposal")
        if contact := (proposal or {}).get("contact"):
            if not _recorded(_contacts_doc(deps, loan_id, doc["replay_id"])["contacts"], contact):
                proposal.update(contact=None, delivery_blocked="stale_quote")
        unsent = (doc["status"] in ("open", "proposal_pending", "superseded", "paid")
                  or bool((proposal or {}).get("delivery_blocked")))
        doc["balance_cents"] = balance
        if unsent:
            status = "superseded" if balance else "paid"
            if doc["status"] != "restructure_pending":
                doc["status"] = status
            if proposal and proposal["status"] in ("pending_officer", "superseded", "paid"):
                proposal["status"] = status
        if deps.store.replace(ALERTS, doc, doc.get("_etag")):
            return unsent and balance > 0
    raise RuntimeError(f"추심 잔액 기록 충돌: {case_id}")


def _repayment_week(
    deps: Deps,
    loan_id: str,
    replay_id: str,
    loan: dict[str, Any],
    visible: list[UsdTransaction],
    lo: date,
    hi: date,
    week: int,
    entry: dict[str, Any],
) -> None:
    """이번 주 상환 안내(3일 전, 조기경보 1단계 뒤 5일 전) 발송, 상환일 납부·미납 판정. 미납이면 추심 건을 연다."""
    led = loan.get("repayment")
    if not led:
        return
    stage1 = (loan["monitoring"].get("escalation") or {}).get("stage1")
    early_from = date.fromisoformat(stage1["on"]) if isinstance(stage1, dict) else None
    amount_key, paid_key, balance_key = "amount_cents", "paid_cents", "balance_cents"
    installment = _installment(led)
    ev = week_events(led["schedule"], visible, lo, hi, early_from=early_from,
                     installment_cents=installment, loan_id=loan_id)
    by_key = {item_key(s): s for s in led["schedule"]}
    early, regular = _due_reminders(led["schedule"], ev, lo, early_from)
    if early or regular:
        contacts = _contacts_doc(deps, loan_id, replay_id)
        # 자동 안내는 시뮬레이션 안내일 10:00 KST에 보낸 것으로 보고 공정 연락 규칙을 적용한다.
        for key, on in early:
            item = by_key[key]
            ref = f"{_reminder_ref(replay_id, item)}-e"
            sent = next((c for c in contacts["contacts"] if c.get("ref") == ref and c.get("by") == "early_reminder"), None)
            if sent is None:
                text = (f"An automatic payment of {format_usd(item_amount(item, installment))} is scheduled "
                        f"for {item['due_on']}. Please check your available balance.")
                sent = remind(ref, contacts["contacts"], on, sim_now(on), script_id="early_reminder",
                              by="early_reminder", text=text)
                _reserve_contact(deps, loan_id, sent)
                contacts["contacts"].append(sent)
            item.update(early_reminded_on=sent["on"], early_reminder_status=sent["status"])
        for key, on in regular:
            item, ref = by_key[key], _reminder_ref(replay_id, by_key[key])
            sent = next((c for c in contacts["contacts"] if c.get("ref") == ref and c.get("by") == "reminder"), None)
            if sent is None:
                sent = remind(ref, contacts["contacts"], on, sim_now(on), text=(
                    f"Your payment of {format_usd(item_amount(item, installment))} is due on {item['due_on']}."))
                _reserve_contact(deps, loan_id, sent)
                contacts["contacts"].append(sent)
            item.update(reminded_on=sent["on"], reminder_status=sent["status"])
        _save_contacts(deps, contacts)
    open_cases = list(ev.missed)
    for key, allocations in ev.allocations.items():
        item = by_key[key]
        item.setdefault("allocations", []).extend(allocations)
        paid = item.get(paid_key, 0) + sum(a[amount_key] for a in allocations)
        balance = item_amount(item, installment) - paid
        item.update({paid_key: paid, balance_key: balance}, status="partial" if balance else "paid",
                    txn_id=allocations[-1]["txn_id"])
        if item.get("case_id") and _adjust_case(deps, loan_id, item["case_id"], balance):
            open_cases.append(key)
    mon = loan["monitoring"]
    missed_keys = set(ev.missed) | {item_key(s) for s in led["schedule"]
                                    if s.get("case_id") or s["status"] in ("partial", "missed")
                                    or any(a["booked_on"] > s["due_on"] for a in s.get("allocations", ()))}
    for key in open_cases:
        item, case_id = by_key[key], f"rc-{replay_id}-{key}"
        contact_on = hi.isoformat() if item.get("case_id") else max(
            [item["due_on"], *(a["booked_on"] for a in item.get("allocations", ()))]
        )
        if item.get("case_id"):
            # A different ID binds officer decisions (including queued retries) to this quote.
            case_id += f"-b{item[balance_key]}"
        if item["status"] == "scheduled":
            item.update({paid_key: 0, balance_key: item_amount(item, installment)}, status="missed")
        item["case_id"] = case_id
        mon.setdefault("case_ids", []).append(case_id)
        entry.setdefault("case_ids", []).append(case_id)
        entry["case_id"] = entry["case_ids"][0]
        if deps.store.read(ALERTS, case_id, loan_id):
            continue  # Case was already saved before a failed week commit.
        recent = _recent_alert(deps, loan, loan_id)
        deps.store.upsert(
            ALERTS,
            {
                "id": case_id,
                "kind": "repayment_case",
                **_meta(loan),
                "case_id": case_id,
                "loan_id": loan_id,
                "replay_id": replay_id,
                "week": week,
                "as_of": contact_on,
                "installment": {"no": item["no"], "due_on": item["due_on"],
                                amount_key: item[balance_key]},
                balance_key: item[balance_key],
                "missed_count": sum(by_key[k]["due_on"] <= contact_on for k in missed_keys),
                "recent_alert": recent,
                "status": "open",
                "created_at": deps.clock().isoformat(),
                "collections": None,
                "proposal": None,
                "restructure": None,
                "event_error": None,
            },
        )
    # 주차 기록은 회차 번호로 남긴다(옛 주차 기록과 같은 형태).
    entry["repayment"] = {
        "reminders": [by_key[k]["no"] for k in ev.reminders],
        "paid": [by_key[k]["no"] for k, _ in ev.paid],
        "missed": [by_key[k]["no"] for k in ev.missed],
    }


def _recent_alert(deps: Deps, loan: dict[str, Any], loan_id: str) -> dict[str, Any] | None:
    """미납 추심 건에 싣는 최근 경보. 열린 사건의 가장 최근 경보만이다(없으면 None, 스펙 §7.4)."""
    incident = (loan["monitoring"].get("watch") or {}).get("open")
    alert_id = incident.get("alert_id") if incident else None
    a = deps.store.read(ALERTS, alert_id, loan_id) if alert_id else None
    if not a:
        return None
    return {
        "alert_id": a.get("alert_id") or a.get("id"),
        "week": a.get("week"),
        "severity": a.get("severity"),
        "summary": a.get("summary"),
        "signals": [s["kind"] for s in a.get("signals") or []],
        # 경보 원인은 추심 입력에 그대로 싣는다(스펙 §7.4). 옛 경보 문서엔 없어 None·[]가 된다.
        "primary_cause": a.get("primary_cause"),
        "secondary_causes": list(a.get("secondary_causes") or []),
        # 확인할 조치는 추심 제안서 근거에 싣는다. 옛 경보 문서엔 없어 None이 된다.
        "check_action": a.get("check_action"),
    }


def _publish_alert(deps: Deps, loan_id: str, alert_id: str) -> None:
    message = AlertRaised(type=TOPIC_ALERT, loan_id=loan_id, alert_id=alert_id).model_dump(mode="json")
    message.update(_meta(deps.store.read(ALERTS, alert_id, loan_id)))
    try:
        deps.events.publish(TOPIC_ALERT, message, f"{TOPIC_ALERT}:{alert_id}", session_id=loan_id)  # type: ignore[union-attr]
    except Exception as e:  # noqa: BLE001 - 주차 처리는 끝났다. 경보는 콘솔에 남고 발행 실패를 기록한다
        _mark_publish_failed(deps, loan_id, alert_id, e)


def _publish_case(deps: Deps, loan_id: str, case_id: str) -> bool:
    case = deps.store.read(ALERTS, case_id, loan_id)
    if case is None:
        raise RuntimeError(f"발행할 추심 건 없음: {case_id}")
    if case.get("event_error"):
        return False
    if case.get("collections") is not None or case.get("event_published"):
        return True
    fields = dict(type=TOPIC_REPAYMENT, loan_id=loan_id, case_id=case_id)
    message = UsdRepaymentUpdated(**_meta(case), **fields, balance_cents=case["balance_cents"]).model_dump(mode="json")
    try:
        deps.events.publish(TOPIC_REPAYMENT, message, f"{TOPIC_REPAYMENT}:{case_id}", session_id=loan_id)  # type: ignore[union-attr]
    except Exception as e:  # noqa: BLE001 - 추심 건은 남고 발행 실패를 기록한다. 주차 핸들러가 직접 잇는다
        case["event_error"] = f"{type(e).__name__}: {e}"[:300]
    else:
        case["event_published"] = True
    # 발행 직후 추심 구독자가 쓴 제안을 덮지 않는다. 충돌 시 같은 메시지 ID로 복구한다.
    if not deps.store.replace(ALERTS, case, case.get("_etag")):
        raise RuntimeError(f"추심 이벤트 발행 결과 기록 충돌: {case_id}")
    return bool(case.get("event_published"))


def _mark_publish_failed(deps: Deps, loan_id: str, doc_id: str, e: Exception) -> None:
    doc = deps.store.read(ALERTS, doc_id, loan_id)
    if doc is not None:
        doc["event_error"] = f"{type(e).__name__}: {e}"[:300]
        deps.store.upsert(ALERTS, doc)


def _deliver_replay(deps: Deps, loan_id: str, replay_id: str,
                    work: Callable[[], dict[str, Any] | None]) -> dict[str, Any] | None:
    loan = deps.store.read(LOANS, loan_id, loan_id)
    mon = (loan or {}).get("monitoring") or {}
    if mon.get("replay_id") != replay_id or mon.get("status") in ("failed", "stopped"):
        return None
    if not _resume_blocker(deps, loan):
        try:
            return work()
        except ConsentEnded:
            # Only confirmed withdrawal/expiry is terminal. Storage failures still need delivery retries.
            if not _resume_blocker(deps, loan):
                raise

    _stop_withdrawn_replay(deps, loan_id, replay_id)
    return None


def _stop_withdrawn_replay(deps: Deps, loan_id: str, replay_id: str) -> None:
    def stop(current: dict) -> bool | None:
        replay = current.get("monitoring") or {}
        if (replay.get("replay_id") != replay_id or replay.get("status") in ("failed", "completed", "stopped")
                or not _resume_blocker(deps, current)):
            return False
        now = deps.clock().isoformat()
        replay.update(status="stopped", error="monitoring_consent_ended", stopped_at=now)
        replay.pop("pending_resume", None)
        current["updated_at"] = now

    update_doc(deps.store, LOANS, loan_id, loan_id, stop)


def handle_flow_update(deps: Deps, body: str) -> dict[str, Any] | None:
    try:
        msg = _command(deps, body, FlowUpdated)
    except ValueError:
        log.info("flow.updated 형식이 아닌 메시지 무시(스모크 등)")
        return None
    return _deliver_replay(deps, msg.loan_id, msg.replay_id, lambda: _deliver_week(deps, msg))


def _deliver_week(deps: Deps, msg: FlowUpdated) -> dict[str, Any] | None:
    entry = process_week(deps, msg.loan_id, msg.replay_id, msg.week)
    # 재전달(이미 처리한 주차)이어도 다음 주차 발행이 빠졌을 수 있어 저장된 주차 기록으로 다시 판단한다.
    last = entry or _week_entry(deps, msg.loan_id, msg.replay_id, msg.week)
    if last is None:
        return entry
    ids = _week_cases(last)
    for case_id in ids:
        if not _publish_case(deps, msg.loan_id, case_id):
            run_collections(deps, msg.loan_id, case_id, replay_id=msg.replay_id)
    _continue(deps, msg.loan_id, msg.replay_id, msg.week, ids[0] if ids else None)
    return entry


def _week_entry(deps: Deps, loan_id: str, replay_id: str, week: int) -> dict[str, Any] | None:
    mon = ((deps.store.read(LOANS, loan_id, loan_id) or {}).get("monitoring")) or {}
    if mon.get("replay_id") != replay_id or mon.get("processed_week") != week or not mon.get("weeks"):
        return None
    return mon["weeks"][-1]


def _contacts_doc(deps: Deps, loan_id: str, replay_id: str) -> dict[str, Any]:
    cid = f"contacts-{replay_id}"
    return deps.store.read(ALERTS, cid, loan_id) or {
        **_meta(deps.store.read(LOANS, loan_id, loan_id)), "id": cid, "loan_id": loan_id, "replay_id": replay_id,
        "contacts": []}


def _contact_identity(item: dict[str, str]) -> str:
    # Preserve hashes in existing cap windows. A tagged pair cannot equal a modern string ref.
    ref = item.get("ref") or ["legacy_alert", item["alert_id"]]
    return hashlib.sha256(json.dumps([item["loan_id"], ref, item["by"], item["on"]]).encode()).hexdigest()


def _reserve_contact(deps, loan_id, entry):
    """Reserve before delivery: conflicting loans cannot both consume the last slot.

    A failed subsequent loan write may temporarily overcount, never permit an extra send.
    Only identities and dates (not messages, balances or currency) cross loan partitions.
    """
    if entry["status"] != "sent":
        return
    borrower = deps.store.read(LOANS, loan_id, loan_id)["applicant_id"]
    partition = "cap-" + hashlib.sha256(borrower.encode()).hexdigest()
    slot = _contact_identity(dict(entry, loan_id=loan_id))
    on = date.fromisoformat(entry["on"])
    ends = [on + timedelta(days=i) for i in range(7)]
    for _ in range(WRITE_ATTEMPTS):
        writes, prior = [], None
        for end in ends:
            key = f"{partition}:{end}"
            doc = deps.store.read(ALERTS, key, partition)
            if doc is None:
                if prior is None:
                    prior = deps.store.prior_contact_slots(borrower, (on - timedelta(days=6)).isoformat(),
                                                           ends[-1].isoformat())
                doc = dict(id=key, loan_id=partition, slots=sorted({_contact_identity(s) for s in prior if
                           (end - timedelta(days=6)).isoformat() <= s["on"] <= end.isoformat()}))
            if slot not in doc["slots"]:
                if len(doc["slots"]) >= MAX_CONTACTS_PER_7_DAYS:
                    entry.update(status="deferred", reason="weekly_limit")
                    return
                doc["slots"].append(slot)
                writes.append(doc)
        if not writes or deps.store.replace_batch(ALERTS, partition, writes):
            return
    raise RuntimeError("Borrower contact reservation conflict")


def _save_contacts(deps: Deps, contacts: dict[str, Any]) -> None:
    if not deps.store.replace_batch(ALERTS, contacts["loan_id"], [contacts]):
        raise RuntimeError(f"연락 기록 충돌: {contacts['id']}")


def run_collections(deps: Deps, loan_id: str, case_id: str, *, replay_id: str | None = None) -> dict[str, Any] | None:
    """추심 에이전트 제안을 제안서로 저장한다. 단계 자율(autonomy_for)이 auto면 사전 승인 문구를 바로 보내고(by="agent"),
    아니면 심사역 승인을 기다린다(발송은 심사역 결정 뒤)."""
    doc = deps.store.read(ALERTS, case_id, loan_id)
    loan = deps.store.read(LOANS, loan_id, loan_id)
    if doc is None or loan is None or doc.get("kind") != "repayment_case":
        return None
    if replay_id is not None and (doc["replay_id"] != replay_id or (loan.get("monitoring") or {}).get("replay_id") != replay_id):
        return None
    if doc.get("collections") is not None:
        # 자동 발송 문서를 쓴 뒤 연락 기록 전에 실패했으면 재전달 때 기록한다(ref·by로 중복 제거).
        if (doc.get("proposal") or {}).get("decided_by") == "agent":
            _append_contact(deps, loan_id, case_id)
        return None
    if doc.get("status") in ("paid", "superseded"):
        return None
    contacts = _contacts_doc(deps, loan_id, doc["replay_id"])["contacts"]
    if not (is_usd(loan) and is_usd(doc)):
        raise ValueError("Collection case does not match loan product")
    raw = load_case_raw("loans", loan, deps.raw, lambda *_: None)
    if raw is None:
        raise ValueError("Missing USD collection sources")
    mask = build_pseudonymizer(deps.pseudonym_key, *raw).mask
    case, now = RepaymentCase.from_doc(doc), deps.clock()
    prior = deps.store.prior_contact_slots(loan["applicant_id"], (case.contact_on - timedelta(days=6)).isoformat(),
                                          case.contact_on.isoformat())
    count = len({_contact_identity(s) for s in prior})
    ctx = CollectionsContext(case=case, contacts=contacts, now=now, mask=mask, borrower_contacts_7d=count)
    result = run_consent_agent(deps, loan["monitoring"]["consent_id"], act, ctx, model=deps.collections_model)
    escalation = [c for c in contacts if c.get("by") == "early_warning"]
    proposal = build_proposal(case, result.draft or {}, contacts, now, escalation, mask, borrower_contacts_7d=count)
    autonomy = autonomy_for(case, proposal, enabled=deps.collections_auto_send)
    status = "proposal_pending"
    if autonomy["mode"] == "auto":
        blocked = fair_check(contacts, case.contact_on, now)
        if blocked is None:
            settled = settle_proposal(proposal, "approve", text=None, include_hardship=None, reason=AUTO_SEND_REASON,
                                      contacts=contacts, now=now, officer_id="", case=case, by="agent")
            if settled.errors:
                blocked = "invalid_text"
            elif settled.contact["status"] != "sent":  # type: ignore[index]
                blocked = settled.contact["reason"]  # type: ignore[index]
            else:
                proposal, status = settled.proposal | {"contact": settled.contact}, "contacted"
        if blocked is not None:
            autonomy = {"mode": "officer", "reasons": [f"send_time_check:{blocked}"]}
    doc["proposal"] = {**proposal, "autonomy": autonomy}
    doc["collections"] = {
        "decision": result.decision,
        "reason": result.reason,
        "contacts": [],
        "record": result.record,
        "at": now.isoformat(),
    }
    doc["status"] = status
    # 재시도 때 collections가 있으면 다시 제안하지 않는다(에이전트를 두 번 부르지 않는다).
    if not deps.store.replace(ALERTS, doc, doc.get("_etag")):
        raise RuntimeError(f"추심 제안 기록 충돌: {case_id}")
    if status == "contacted":
        # 문서를 먼저 쓴 뒤 연락을 기록한다(심사역 승인과 같다). 교차 대출 한도에 걸리면 deferred가 된다.
        _append_contact(deps, loan_id, case_id)
    return doc["collections"]


def handle_repayment_updated(deps: Deps, body: str) -> dict[str, Any] | None:
    try:
        msg = _command(deps, body, UsdRepaymentUpdated)
    except ValueError:
        log.info("repayment.updated 형식이 아닌 메시지 무시")
        return None
    doc = deps.store.read(ALERTS, msg.case_id, msg.loan_id)
    if doc is None or doc.get("kind") != "repayment_case":
        return None

    def deliver() -> dict[str, Any] | None:
        result = run_collections(deps, msg.loan_id, msg.case_id, replay_id=doc["replay_id"])
        if deps.events is not None:
            _continue(deps, msg.loan_id, doc["replay_id"], doc["week"], msg.case_id)
        return result

    return _deliver_replay(deps, msg.loan_id, doc["replay_id"], deliver)


def handle_restructure_decision(deps: Deps, body: str) -> bool:
    """restructure-decisions 큐 메시지를 kind별로 처리한다. 반영했으면 True, 버렸으면(중복·형식 오류 등) False."""
    try:
        msg = _command(deps, body, OFFICER_MESSAGE)
    except ValueError:
        log.warning("Invalid servicing decision")
        return False
    if isinstance(msg, RestructureDecision):
        return _decide_restructure(deps, msg)
    if isinstance(msg, CollectionsDecision):
        return _decide_collections(deps, msg)
    if isinstance(msg, PlanChoice):
        return _choose_plan(deps, msg)
    if isinstance(msg, PlanDecision):
        return _decide_plan(deps, msg)
    if isinstance(msg, OfferExpire):
        return _expire_offer(deps, msg)
    if isinstance(msg, AutoAdjustWithdraw):
        return _withdraw_auto_adjust(deps, msg)
    log.warning("아직 처리하지 않는 결정 종류: %s %s", msg.kind, msg.loan_id)
    return False


def _decide_on_loan(deps: Deps, loan_id: str, decide: Any) -> bool:
    """대출 문서에 결정을 etag로 쓰고 대기 항목을 갱신한다. decide(loan)는 True(바꿈)·False(버림)·None(이미 결정됨)을 낸다.

    이미 결정된 건(큐 재전달)은 다시 바꾸지 않고 False지만, 앞선 처리가 대기 항목 갱신 전에 실패했을 수 있어 갱신은 한다.
    """
    for _ in range(WRITE_ATTEMPTS):
        loan = deps.store.read(LOANS, loan_id, loan_id)
        if loan is None:
            log.warning("결정 대상 대출 없음: %s", loan_id)
            return False
        outcome = decide(loan)
        if outcome is None:
            _refresh_hold(deps, loan_id)
            return False
        if not outcome:
            return False
        loan["updated_at"] = deps.clock().isoformat()
        if deps.store.replace(LOANS, loan, loan.get("_etag")):
            _refresh_hold(deps, loan_id)
            return True
    raise RuntimeError(f"동시 수정이 이어져 결정을 기록하지 못함: {loan_id}")


def _withdraw_auto_adjust(deps: Deps, msg: AutoAdjustWithdraw) -> bool:
    """고객의 자동 조정 끄기. 다음 단계부터 비동의 흐름을 따른다. 이미 껐으면 재전달, 동의가 없으면 버린다."""

    def decide(loan: dict[str, Any]) -> bool | None:
        state = auto_adjust_state(loan)
        if state == "off":
            return None
        if state == "none":
            log.warning("자동 조정 동의 없음: %s", msg.loan_id)
            return False
        loan["auto_adjust"].update(withdrawn_at=deps.clock().isoformat(), withdrawn_by=msg.requested_by)
        return True

    return _decide_on_loan(deps, msg.loan_id, decide)


def _keep_stored_auto_adjust(deps: Deps, loan_id: str, loan: dict[str, Any]) -> None:
    """처리 도중(재생 시작, 주차의 단계 결정) 들어온 끄기를 따르도록 저장소의 auto_adjust를 이어받는다(재생 시작은 etag 없이 저장한다)."""
    stored = deps.store.read(LOANS, loan_id, loan_id)
    if stored and stored.get("auto_adjust") is not None:
        loan["auto_adjust"] = stored["auto_adjust"]


def _open_offer_of(loan: dict[str, Any], offer_id: str) -> tuple[dict[str, Any] | None, bool | None]:
    """(제안, 판정). 판정 False면 버림(제안 없음·다른 제안), None이면 이미 닫힌 제안, True면 열린 제안."""
    offer = (loan.get("repayment") or {}).get("offer")
    if not offer or offer.get("offer_id") != offer_id:
        log.warning("해당 플랜 제안 없음: %s %s", loan.get("id"), offer_id)
        return None, False
    if offer.get("status") != "open":
        log.warning("이미 닫힌 플랜 제안(%s): %s", offer.get("status"), offer_id)
        return offer, None
    return offer, True


def _choose_plan(deps: Deps, msg: PlanChoice) -> bool:
    """고객의 플랜 선택. 유지면 제안만 닫고, 이동·분할이면 심사역 승인을 기다리는 플랜 변경 요청을 만든다.
    만료(심사역의 "고객 응답 없이 계속")·응답이 끝난 제안에 온 선택은 버린다."""

    def decide(loan: dict[str, Any]) -> bool | None:
        offer, state = _open_offer_of(loan, msg.offer_id)
        if not state:
            return state
        option = next((o for o in offer.get("options") or () if o["option"] == msg.option), None)  # type: ignore[union-attr]
        if option is None:
            log.warning("제안에 없는 옵션: %s %s", msg.offer_id, msg.option)
            return False
        now = deps.clock().isoformat()
        keep = msg.option == "keep"
        offer.update(status="kept" if keep else "chosen", choice=msg.option, responded_at=now)  # type: ignore[union-attr]
        if not keep:
            loan["repayment"]["plan_change"] = {
                "change_id": f"pc-{loan['monitoring']['replay_id']}",
                "option": msg.option,
                "items": option["items"],
                "replaces": option["replaces"],
                "status": "pending_officer",
                "requested_at": now,
                "officer_id": None,
                "decided_at": None,
                "reason": None,
            }
        return True

    return _decide_on_loan(deps, msg.loan_id, decide)


def _decide_plan(deps: Deps, msg: PlanDecision) -> bool:
    """플랜 변경 승인·반려(반려는 사유 필수). 승인하면 일정을 바꾸고 변경 이력을 남긴다. 이력의 applied_from은
    공개된 주차 다음 날이라 흐름 덧씌우기(apply_plan)가 공개된 주차의 거래·판정을 바꾸지 않는다."""
    reason = msg.reason.strip()
    if msg.decision == "decline" and not reason:
        log.warning("플랜 변경 반려 사유 없음: %s", msg.change_id)
        return False

    blocked = False

    def decide(loan: dict[str, Any]) -> bool | None:
        nonlocal blocked
        blocked = False
        led = loan.get("repayment") or {}
        change = led.get("plan_change")
        if not change or change.get("change_id") != msg.change_id:
            log.warning("해당 플랜 변경 요청 없음: %s", msg.change_id)
            return False
        if change.get("status") != "pending_officer":
            log.warning("이미 결정된 플랜 변경 요청: %s", msg.change_id)
            return None
        now = deps.clock().isoformat()
        if msg.decision == "approve":
            mon = loan["monitoring"]
            # 멈춘 동안 processed_week == paused_week. 재생이 끝난 뒤에도 공개된 주차는 processed_week까지다.
            applied_from = date.fromisoformat(mon["flow_start"]) + timedelta(days=7 * mon["processed_week"])
            by_key = {item_key(s): s for s in led["schedule"]}
            gone = [by_key.get(k) for k in change["replaces"]]
            if any(s is None or s["status"] != "scheduled" or date.fromisoformat(s["due_on"]) < applied_from
                   for s in gone) or any(date.fromisoformat(i["due_on"]) < applied_from for i in change["items"]):
                log.warning("공개됐거나 판정된 회차라 플랜 변경을 반영할 수 없음: %s", msg.change_id)
                return False
            entry = _history_entry(led, change, applied_from, officer_id=msg.officer_id, decided_at=now)
            history = [*(led.get("plan_history") or ()), entry]
            try:
                apply_plan(_stored_flow(deps, mon["consent_id"]), history, loan_id=msg.loan_id)
            except AmbiguousScheduledDebit as exc:
                blocked = True
                if change.get("validation_error") == str(exc):
                    return False
                change["validation_error"] = str(exc)
                return True  # Persist the reason, not the schedule change.
            led["schedule"] = apply_change(led["schedule"], change)
            led["plan_history"] = history
        change.pop("validation_error", None)
        change.update(
            status="approved" if msg.decision == "approve" else "declined",
            officer_id=msg.officer_id, decided_at=now, reason=reason,
        )
        return True

    return _decide_on_loan(deps, msg.loan_id, decide) and not blocked


def _expire_offer(deps: Deps, msg: OfferExpire) -> bool:
    """심사역의 "고객 응답 없이 계속": 열린 제안을 만료로 닫는다. 그 뒤에 온 고객 선택은 버린다."""

    def decide(loan: dict[str, Any]) -> bool | None:
        offer, state = _open_offer_of(loan, msg.offer_id)
        if not state:
            return state
        offer.update(status="expired", expired_at=deps.clock().isoformat(), expired_by=msg.officer_id)  # type: ignore[union-attr]
        return True

    return _decide_on_loan(deps, msg.loan_id, decide)


def _decide_restructure(deps: Deps, msg: RestructureDecision) -> bool:
    for _ in range(WRITE_ATTEMPTS):
        doc = deps.store.read(ALERTS, msg.alert_id, msg.loan_id)
        request = (doc or {}).get("restructure")
        if not request or request.get("status") != "pending_officer":
            log.warning("대기 중인 재조정 요청 없음: %s", msg.alert_id)
            if request:
                # 재전달: 결정은 기록됐지만 대기 항목 갱신 전에 실패했을 수 있다. 다시 결정하지 않고 상태만 고친다.
                _refresh_hold(deps, msg.loan_id)
            return False
        status = "approved" if msg.decision == "approve" else "declined"
        request.update(
            status=status, officer_id=msg.officer_id, reason=msg.reason, decided_at=deps.clock().isoformat()
        )
        doc["status"] = f"restructure_{status}"  # type: ignore[index]
        if deps.store.replace(ALERTS, doc, doc.get("_etag")):  # type: ignore[arg-type, union-attr]
            break
    else:
        raise RuntimeError(f"동시 수정이 이어져 재조정 결정을 기록하지 못함: {msg.alert_id}")
    _refresh_hold(deps, msg.loan_id)
    return True


def _contact_day_if_current(deps: Deps, case: dict[str, Any]) -> date | None:
    loan = deps.store.read(LOANS, case["loan_id"], case["loan_id"]) or {}
    item = current_quoted_installment(loan, case)
    if item is None:
        return None
    mon = loan["monitoring"]
    if mon["processed_week"] >= case["week"]:
        return week_window(date.fromisoformat(mon["flow_start"]), mon["processed_week"])[1]
    return date.fromisoformat(case.get("as_of") or item["due_on"])


def _decide_collections(deps: Deps, msg: CollectionsDecision) -> bool:
    """추심 제안 승인·수정·반려. 추심 건 문서(제안·상태·재조정 요청)를 먼저 쓰고 연락을 기록한 뒤 대기 항목을 갱신한다.

    결정 오류(금지 표현 등)면 문서를 바꾸지 않는다. 제안이 이미 결정됐으면(큐 재전달) 다시 결정하지 않고 False를 돌려주되,
    앞선 처리가 문서를 쓴 뒤 실패했을 수 있으니 제안에 남긴 연락을 기록하고(ref·by로 중복 제거) 대기 항목을 갱신한다.
    """
    for _ in range(WRITE_ATTEMPTS):
        doc = deps.store.read(ALERTS, msg.case_id, msg.loan_id)
        proposal = (doc or {}).get("proposal")
        if (doc or {}).get("kind") != "repayment_case" or not proposal:
            log.warning("대기 중인 추심 제안 없음: %s", msg.case_id)
            return False
        if proposal.get("status") != "pending_officer":
            log.warning("이미 결정된 추심 제안: %s", msg.case_id)
            if proposal.get("contact") is not None:
                _append_contact(deps, msg.loan_id, msg.case_id)
            _refresh_hold(deps, msg.loan_id)
            return False
        on = _contact_day_if_current(deps, doc)
        if on is None:
            return False
        settled = settle_proposal(
            doc["proposal"],  # type: ignore[index]
            msg.decision,
            text=msg.text,
            include_hardship=msg.include_hardship,
            reason=msg.reason,
            contacts=_contacts_doc(deps, msg.loan_id, doc["replay_id"])["contacts"],  # type: ignore[index]
            now=deps.clock(),
            officer_id=msg.officer_id,
            case=RepaymentCase.from_doc({**doc, "as_of": on.isoformat()}),
        )
        if settled.errors:
            log.warning("추심 결정 반영 불가: %s %s", msg.case_id, settled.errors)
            return False
        doc["proposal"] = settled.proposal | {"contact": settled.contact}  # type: ignore[index]
        if settled.restructure is not None:
            doc["restructure"] = settled.restructure  # type: ignore[index]
            doc["status"] = "restructure_pending"  # type: ignore[index]
        elif settled.contact is None:
            doc["status"] = "rejected"  # type: ignore[index]
        else:
            doc["status"] = "contacted" if settled.contact["status"] == "sent" else "deferred"  # type: ignore[index]
        # 문서를 먼저 쓴다: 같은 결정이 다시 와도 제안이 이미 결정돼 연락을 두 번 남기지 않는다.
        if deps.store.replace(ALERTS, doc, doc.get("_etag")):  # type: ignore[union-attr]
            break
    else:
        raise RuntimeError(f"동시 수정이 이어져 추심 결정을 기록하지 못함: {msg.case_id}")
    if settled.contact is not None:
        _append_contact(deps, msg.loan_id, msg.case_id)
    _refresh_hold(deps, msg.loan_id)
    return True


def _append_contact(deps: Deps, loan_id: str, case_id: str) -> None:
    for _ in range(WRITE_ATTEMPTS):
        case = deps.store.read(ALERTS, case_id, loan_id)
        if not case or not (contact := case["proposal"].get("contact")):
            return
        doc = _contacts_doc(deps, loan_id, case["replay_id"])
        if _recorded(doc["contacts"], contact):
            return
        on = _contact_day_if_current(deps, case)
        if on is None:
            case["proposal"].update(contact=None, delivery_blocked="stale_quote")
            if case["status"] in ("contacted", "deferred"):
                case["status"] = "superseded"
            if deps.store.replace(ALERTS, case, case.get("_etag")):
                return
            continue
        if contact["status"] == "sent":
            now = deps.clock()
            reason = fair_check(doc["contacts"], on, now)
            updated = {**contact, "on": on.isoformat(), "at": now.isoformat()}
            if reason:
                updated.update(status="deferred", reason=reason)
                if case["status"] == "contacted":
                    case["status"] = "deferred"
            _reserve_contact(deps, loan_id, updated)
            if updated["status"] == "deferred" and case["status"] == "contacted":
                case["status"] = "deferred"
            contact = case["proposal"]["contact"] = updated
        doc["contacts"].append(contact)
        # _adjust_case also replaces the case before saving the loan balance. Whichever
        # commits first wins; a changed quote or contact history aborts both batch writes.
        if deps.store.replace_batch(ALERTS, loan_id, [case, doc]):
            return
    # 기록 없이 성공으로 끝내지 않는다: 예외로 큐가 다시 보내게 하고, 재전달 때 제안에 남긴 연락으로 다시 기록한다.
    raise RuntimeError(f"동시 수정이 이어져 연락 기록을 남기지 못함: {loan_id} {case_id}")
