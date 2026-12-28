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

import json
import time
from collections.abc import Callable
from copy import deepcopy
from datetime import date, datetime, timedelta
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from agents.data_assembly import SourceError, build_pseudonymizer
from agents.early_warning import EwContext, EwResult
from agents.incident import incident_id, new_watch, watch_week
from agents.monitoring import WEEKS, week_window
from agents.repayment import usd_schedule
from agents.repayment_plan import AmbiguousScheduledDebit, apply_plan
from agents.usd_early_warning import investigate_usd
from agents.usd_monitoring import UsdObservation, observe_usd
from journey.activities import (
    ENDED_CONSENT,
    Conflict,
    ConsentEnded,
    Deps,
    _drop_if_consent_ended,
    put_consent_raw,
    run_consent_agent,
    raw_container,
    update_doc,
)
from journey.holds import held_status, pending_holds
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
from journey.monitoring_adjustments import (
    _choose_plan,
    _decide_plan,
    _escalate,
    _expire_offer,
    _withdraw_auto_adjust,
)
from journey.monitoring_collections import (
    AUTO_SEND_REASON as AUTO_SEND_REASON,
    _decide_collections,
    _decide_restructure,
    run_collections,
)
from journey.monitoring_common import (
    ALERTS,
    LOANS,
    WRITE_ATTEMPTS,
    _account_flow,
    _case_holds,
    _log_ref,
    _meta,
    _refresh_hold,
    _stored_flow,
    log,
)
from journey.payoff import PayoffCheckpointFailed, _complete_replay, _settle_payoff
from journey.repayment_week import _due_list, _repayment_week
from shared.contracts import UsdProduct, UsdTransaction
from shared.errors import safe_error
from shared.product_context import is_usd, require_product
from shared.usd_source import UsdMarketFlow, UsdPgFlow, UsdProfile

TOPIC_FLOW, TOPIC_ALERT, TOPIC_REPAYMENT = "flow.updated", "alert.raised", "repayment.updated"
# 다음 주차 메시지가 유실된 재생을 job-wake가 잇는 기준. 대기 시간은 토픽 중복 감지 창(10분)보다 길어야 재발행이 버려지지 않는다.
REPLAY_STALL = timedelta(minutes=15)
REPLAY_STALL_MAX_AGE = timedelta(hours=24)  # 오래 버려진 재생은 되살리지 않는다(LLM 비용·부하 측정에 섞이지 않게)
REPLAY_RECOVERY_LIMIT = 3  # 같은 주차 재발행 상한. 넘으면 failed로 두고 콘솔에서 다시 시작한다
REPLAY_WEEK_LOST = "replay_week_lost"


class OutOfOrder(RuntimeError):
    """앞 주차가 처리되지 않았다. 메시지를 되돌려 재시도하게 한다."""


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


def _fetch_account_flow(deps, token, terms):
    try:
        return deps.mock.fetch("flow", token, terms)
    except Exception:
        pass  # Transport and validation errors can contain the rejected body.
    raise ValueError("account_flow_unavailable")


def _mask_and_flow(deps: Deps, loan: dict[str, Any]) -> tuple[UsdProfile, list[UsdTransaction], Any]:
    """심사 프로필, 승인된 상환 플랜 변경(plan_history)을 덧씌운 사후 흐름, 가명화기(원본 흐름으로 만든다)."""
    profile = UsdProfile.model_validate(
        deps.raw.get_json(raw_container(loan["underwriting_consent_id"]), "profile.json")
    )
    txns = _stored_flow(deps, loan["monitoring"]["consent_id"])
    history = (loan.get("repayment") or {}).get("plan_history") or []
    return profile, apply_plan(txns, history, loan_id=loan["id"]), build_pseudonymizer(deps.key(), profile, txns).mask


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
                _settle_payoff(deps, loan_id, mon["replay_id"])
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
        loan["monitoring"].update(status="failed", error=safe_error(e))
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
    if req.action == "recover":
        mon = (deps.store.read(LOANS, req.loan_id, req.loan_id) or {}).get("monitoring") or {}
        if mon.get("replay_id") != req.replay_id:
            log.warning("다른 재생의 복구 명령이라 무시 ref=%s", _log_ref(req.loan_id))
            return None
        recovered = recover_stalled_replay(deps, req.loan_id, deps.clock())
        return {"loan_id": req.loan_id, "replay_id": req.replay_id, "recovered": recovered}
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
        _settle_payoff(deps, loan_id, replay_id)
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
                outcome = "payoff_pending" if mon.get("payoff_pending") else "completed"
                return False
            loan["updated_at"] = deps.clock().isoformat()
            if isinstance(e, ConsentEnded):
                mon.update(status="stopped", error="monitoring_consent_ended", stopped_at=loan["updated_at"])
            else:
                mon.update(status="failed", error=safe_error(e))
            outcome = "recorded"

        try:
            update_doc(deps.store, LOANS, loan_id, loan_id, mark)
        except Conflict:
            log.warning("동시 수정이 이어져 인라인 재생 실패를 기록하지 못함: %s %s", loan_id, replay_id)
        if outcome in ("completed", "payoff_pending"):
            log.error("완료된 재생의 후속 처리 실패 ref=%s reason=%s", _log_ref(loan_id), type(exc).__name__)
            if outcome == "payoff_pending":
                # 완료 쓰기의 응답만 유실된 경우 원래 명령이 정산부터 이어 간다.
                raise PayoffCheckpointFailed("Payoff pending after completion") from None
        elif outcome == "recorded" and not isinstance(e, ConsentEnded):
            log.exception("인라인 재생 실패: %s %s", loan_id, replay_id)


def _week_cases(entry: dict[str, Any]) -> list[str]:
    return entry.get("case_ids") or ([entry["case_id"]] if entry.get("case_id") else [])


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


def _continue(deps: Deps, loan_id: str, replay_id: str, week: int, case_id: str | None) -> None:
    if _after_week(deps, loan_id, replay_id, week, case_id) == "next":
        _publish_week(deps, loan_id, replay_id, week + 1)


def stalled_replay_due(loan: dict[str, Any] | None, now: datetime) -> tuple[str, int, int] | None:
    """멈춘 재생을 지금 이어야 하면 (재생 ID, 다시 낼 주차, 이번 시도 회차)를 돌려준다. 읽기만 한다(job-wake도 쓴다).

    26주를 처리하고도 replaying이면 그 주차의 추심 메시지가 유실된 것이다. 이때 주차는 WEEKS + 1로, 시도 횟수를
    세는 키일 뿐 발행되지 않는다(recover_stalled_replay는 추심 메시지만 다시 낸다).
    """
    mon = (loan or {}).get("monitoring") or {}
    if mon.get("status") != "replaying" or mon.get("processed_week", WEEKS + 1) > WEEKS:
        return None
    updated = datetime.fromisoformat(loan["updated_at"])  # type: ignore[index]
    if not now - REPLAY_STALL_MAX_AGE < updated <= now - REPLAY_STALL:
        return None
    week = mon["processed_week"] + 1
    recovery = mon.get("recovery") or {}
    if recovery.get("week") != week:
        return mon["replay_id"], week, 1
    if datetime.fromisoformat(recovery["at"]) > now - REPLAY_STALL:
        return None  # 직전 재발행이 아직 처리 중일 수 있고, 지금 내면 중복 감지 창에 버려진다
    return mon["replay_id"], week, recovery["count"] + 1


def recover_stalled_replay(deps: Deps, loan_id: str, now: datetime) -> bool:
    """메시지가 유실돼 replaying에 멈춘 재생을 잇는다(job-wake의 recover 명령). 재발행하거나 실패를 기록하면 True.

    무엇을 다시 낼지는 주차 핸들러와 같은 판단(_after_week)으로 정한다. 다음 주차로 갈 차례면 다음 주차를,
    그 주차의 추심 건이 열린 채(repayment.updated 유실) 기다리는 중이면 그 추심 메시지를 다시 낸다.
    재발행은 원래 메시지 ID를 쓰므로 원래 메시지가 늦게 와도 같은 주차·추심 건을 두 번 처리하지 않는다.
    """
    if deps.events is None:
        return False
    due = stalled_replay_due(deps.store.read(LOANS, loan_id, loan_id), now)
    if due is None:
        return False
    replay_id, week, _ = due
    state = "next" if week == 1 else _after_week(deps, loan_id, replay_id, week - 1, None)
    if state not in ("next", "waiting") or (state == "next" and week > WEEKS):
        return False
    lost = False

    def mark(doc: dict[str, Any]) -> bool | None:
        nonlocal lost
        current = doc.get("monitoring") or {}
        if (current.get("replay_id") != replay_id or current.get("status") != "replaying"
                or current.get("processed_week") != week - 1):
            return False
        last = current.get("recovery") or {}
        count = last["count"] + 1 if last.get("week") == week else 1
        lost = count > REPLAY_RECOVERY_LIMIT
        if lost:
            current.update(status="failed", error=REPLAY_WEEK_LOST)
            doc["updated_at"] = now.isoformat()
        else:
            # updated_at은 그대로 둔다(바꾸면 24시간 창이 재발행마다 밀린다).
            current["recovery"] = {"week": week, "count": count, "at": now.isoformat()}
        return None

    doc = update_doc(deps.store, LOANS, loan_id, loan_id, mark)
    current = (doc or {}).get("monitoring") or {}
    if lost and current.get("error") == REPLAY_WEEK_LOST:
        log.warning("멈춘 재생 주차를 %s번 다시 냈지만 이어지지 않아 실패로 기록 ref=%s 주차 %s",
                    REPLAY_RECOVERY_LIMIT, _log_ref(loan_id), week)
        return True
    if (current.get("recovery") or {}).get("at") != now.isoformat():
        return False
    if state == "waiting":
        log.warning("멈춘 재생의 추심 메시지를 다시 발행 ref=%s 주차 %s (%s회)",
                    _log_ref(loan_id), week - 1, current["recovery"]["count"])
        for case_id in _week_cases(current["weeks"][-1]):
            case = deps.store.read(ALERTS, case_id, loan_id)
            if case and case.get("status") == "open":
                _send_case_event(deps, loan_id, case_id, case)
        return True
    log.warning("멈춘 재생 주차를 다시 발행 ref=%s 주차 %s (%s회)", _log_ref(loan_id), week, current["recovery"]["count"])
    _publish_week(deps, loan_id, replay_id, week)
    return True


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
    try:
        _send_case_event(deps, loan_id, case_id, case)
    except Exception as e:  # noqa: BLE001 - 추심 건은 남고 발행 실패를 기록한다. 주차 핸들러가 직접 잇는다
        case["event_error"] = safe_error(e)
    else:
        case["event_published"] = True
    # 발행 직후 추심 구독자가 쓴 제안을 덮지 않는다. 충돌 시 같은 메시지 ID로 복구한다.
    if not deps.store.replace(ALERTS, case, case.get("_etag")):
        raise RuntimeError(f"추심 이벤트 발행 결과 기록 충돌: {case_id}")
    return bool(case.get("event_published"))


def _send_case_event(deps: Deps, loan_id: str, case_id: str, case: dict[str, Any]) -> None:
    fields = dict(type=TOPIC_REPAYMENT, loan_id=loan_id, case_id=case_id)
    message = UsdRepaymentUpdated(**_meta(case), **fields, balance_cents=case["balance_cents"]).model_dump(mode="json")
    deps.events.publish(TOPIC_REPAYMENT, message, f"{TOPIC_REPAYMENT}:{case_id}", session_id=loan_id)  # type: ignore[union-attr]


def _mark_publish_failed(deps: Deps, loan_id: str, doc_id: str, e: Exception) -> None:
    doc = deps.store.read(ALERTS, doc_id, loan_id)
    if doc is not None:
        doc["event_error"] = safe_error(e)
        deps.store.upsert(ALERTS, doc)


def _deliver_replay(deps: Deps, loan_id: str, replay_id: str, week: int,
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

    if mon.get("status") == "completed":
        # 철회 후에는 주차·추심 처리를 거치지 않고 완료된 주차의 정산만 복구한다.
        if mon.get("payoff_pending") and mon.get("processed_week") == week:
            _settle_payoff(deps, loan_id, replay_id)
        return None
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
    return _deliver_replay(deps, msg.loan_id, msg.replay_id, msg.week, lambda: _deliver_week(deps, msg))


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

    return _deliver_replay(deps, msg.loan_id, doc["replay_id"], doc["week"], deliver)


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
