"""신청 여정 활동. 외부 I/O는 Deps 포트로만 한다(Azure 어댑터는 adapters.py).

활동은 (deps, payload) -> JSON 직렬화 가능한 값. 워커(runtime)가 Deps를 주입한다.
"""

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import partial
from typing import Any, Protocol, TypeVar
from uuid import uuid4

from pydantic import TypeAdapter

from agents.assess_summary import summarize_attempt
from agents.classify import Category, classify
from agents.data_assembly import assemble, build_pseudonymizer
from agents.features import compute_usd_underwriting
from agents.translator import TRANSLATE_MODEL
from agents.txn_classify import ClassificationCache, Decider, LlmFallback, classify_unresolved
from agents.underwriting import FLAG_ASSESSMENT_UNAVAILABLE, AgentRunner, UnderwritingContext, assess
from agents.usd_monitoring import approval_basis, usd_baseline
from journey.models import (
    CONSENT_SCOPES,
    CONSENT_TTL_DAYS,
    PURPOSE_END_GRACE_DAYS,
    UsdConsentCommand,
    new_lifecycle,
)
from runtime.bus import BusSender
from shared.consent_inbox import INBOX_CONTAINER, envelope_for, inbox_doc
from shared.contracts import UsdProduct, UsdTransaction
from shared.errors import safe_error
from shared.product_context import has_foreign_money, is_usd, validate_usd_evidence
from shared.repayment import usd_installments
from shared.usd_source import UsdMarketplace, UsdProfile, UsdSettlement, UsdTaxFiling

CONTAINERS = ("applications", "consents")
log = logging.getLogger("journey.activities")
ANALYST_MODEL = "gpt-5.6-sol"
REVIEWER_MODEL = "gpt-5.6-luna"
EW_MODEL = "gpt-5.6-luna"
COLLECTIONS_MODEL = "gpt-5.6-luna"
NOTICE_MODEL = "gpt-5.6-luna"
CLASSIFIER_MODEL = "gpt-5.6-luna"
CLASSIFICATION_CONTAINER = "classifications"
ENDED_CONSENT = ("expired", "revoked", "purpose_ended")
LOANS_CONTAINER = "loans"
TOPIC_CONSENT = "consent.events"  # 큐 consent(워커)와 이름 공간이 같아 토픽은 .events를 붙인다.
EVENT_CONSENT_GRANTED = "consent.granted"
_USD_TRANSACTIONS = TypeAdapter(list[UsdTransaction])
_USD_FILINGS = TypeAdapter(list[UsdTaxFiling])
_USD_PG = TypeAdapter(list[UsdSettlement])
# 동의 수명주기 종료 동작 → 신청 철회 사유(그 밖의 동작은 만료)
_ENDED_ACTION_REASON = {"revoke": "consent_revoked", "purpose_end": "consent_purpose_ended"}


def consent_end_reason(consent: Mapping[str, Any] | None, now: datetime) -> str | None:
    """동의가 끝났으면 신청 철회 사유(graph.WITHDRAWAL_REASONS)를, 살아 있으면 None을 돌려준다.

    문서가 없거나 만료 시각을 읽을 수 없으면 끝난 것으로 본다(결정 경로 fail-closed).
    """
    if consent is None:
        return "consent_missing"
    status = consent.get("status")
    if status in ENDED_CONSENT:
        return f"consent_{status}"
    lc = consent.get("lifecycle")
    if isinstance(lc, dict) and lc.get("state") in ("deleting", "deleted", "deletion_failed"):
        action = (lc.get("ended") or {}).get("action")
        return _ENDED_ACTION_REASON.get(action, "consent_expired")
    try:
        expires = datetime.fromisoformat(consent["expires_at"])
    except (KeyError, TypeError, ValueError):
        return "consent_expired"
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    return "consent_expired" if expires <= now else None


class DocumentStore(Protocol):
    def create_if_absent(self, container: str, document: dict[str, Any]) -> None:
        """최초 문서만 원자적으로 생성한다. 이미 있으면 변경 없이 성공한다."""
        ...

    def upsert(self, container: str, document: dict[str, Any]) -> None: ...
    def read(self, container: str, item_id: str, partition_key: str) -> dict[str, Any] | None: ...
    def prior_contact_slots(self, borrower: str, lo: str, hi: str) -> list[dict[str, str]]: ...
    def pending_raw_repairs(self) -> list[str]: ...
    # job-wake 질의. 시각 인자는 ISO 문자열이고, 오프셋이 달라도 실제 시각으로 비교한다.
    def due_journeys(self, now_iso: str) -> list[str]: ...
    def stale_runnings(self, before_iso: str) -> list[str]: ...
    def unclaimed_dispatches(self, now_iso: str) -> list[str]: ...
    def pending_outboxes(self, before_iso: str) -> list[tuple[str, str]]: ...
    def due_consents(self, now_iso: str) -> list[str]: ...
    def pending_inbox(self, before_iso: str | None) -> list[dict[str, Any]]: ...
    def stalled_replays(self, before_iso: str, after_iso: str) -> list[str]:
        """사후 재생이 replaying인 채 멈췄고(26주 처리 뒤 추심 대기 포함) 마지막 갱신(updated_at)이 (after_iso, before_iso]인 대출 ID."""
        ...

    def recent_changes(self, container: str, since_ts: int, until_ts: int) -> list[dict[str, Any]]:
        """_ts(초)가 [since_ts, until_ts]인 문서의 {id, pk, _etag}. 번역 요청 재발행용."""
        ...

    def replace(self, container: str, document: dict[str, Any], etag: str | None) -> bool:
        """etag가 같을 때만 교체한다. 다른 쓰기가 끼어들었으면 False."""
        ...

    def replace_batch(self, container: str, partition_key: str, documents: list[dict[str, Any]]) -> bool:
        """One transaction: replace each observed ETag or create if absent. Never partially commit."""
        ...


class RawStore(Protocol):
    def open_container(self, container: str) -> None:
        """Create the unique namespace once, before publishing a new grant."""
        ...
    def put_json(self, container: str, name: str, value: Any) -> None:
        """Upload only to an existing namespace. Never recreate a deleted container."""
        ...
    def get_json(self, container: str, name: str) -> Any | None: ...
    def manifest(self, container: str) -> list[dict[str, Any]] | None:
        """[{name, size, sha256}]. 컨테이너가 없으면 None."""
        ...
    def delete_container(self, container: str) -> bool:
        """삭제했으면 True, 원래 없었으면 False."""
        ...


class MockApi(Protocol):
    def create_consent(self, applicant_id: str, scopes: list[str], purpose: str, ttl_days: int,
                       *, product: UsdProduct | None = None) -> dict[str, Any]: ...
    def reissue_token(self, consent_id: str, scopes: list[str]) -> dict[str, Any]:
        """같은 동의로 범위를 좁힌 토큰을 다시 받는다. 실패는 SourceError(상태). 응답 본문은 남기지 않는다."""
        ...
    def fetch(self, source: str, token: str, params: Mapping[str, str | int] | None = None) -> Any: ...
    def revoke(self, consent_id: str) -> str:
        """Only revoked acknowledges a persistent tombstone. Absent/unacknowledged require retry."""
        ...


class QueueSender(Protocol):
    def send(self, queue: str, message: dict[str, Any]) -> None: ...


class PolicyApi(Protocol):
    def decide(self, features: dict[str, Any]) -> dict[str, Any]: ...


class Publisher(Protocol):
    def publish(
        self, topic: str, message: dict[str, Any], message_id: str, session_id: str | None = None
    ) -> None: ...


@dataclass(frozen=True)
class Deps:
    store: DocumentStore
    raw: RawStore
    mock: MockApi
    policy: PolicyApi
    events: Publisher | None
    pseudonym_key: bytes | Callable[[], bytes]
    clock: Callable[[], datetime]
    agents: AgentRunner | None = None
    decider: Decider | None = None
    cache: ClassificationCache | None = None
    classifier_model: str = CLASSIFIER_MODEL
    analyst_model: str = ANALYST_MODEL
    reviewer_model: str = REVIEWER_MODEL
    ew_model: str = EW_MODEL
    collections_model: str = COLLECTIONS_MODEL
    # 저위험 첫 연체 추심 문구를 심사역 승인 없이 자동 발송한다(단계 자율). False면 모든 추심 제안이 승인을 기다린다.
    collections_auto_send: bool = True
    queue: QueueSender | None = None
    notice_model: str = NOTICE_MODEL
    translator: Any | None = None
    translate_model: str = TRANSLATE_MODEL
    # 인라인 재생(Service Bus 꺼짐)에서 한 주차가 최소 이만큼 걸리도록 쉰다. 0이면 쉬지 않는다(테스트 기본).
    week_pace_seconds: float = 0.0
    sleep: Callable[[float], None] = time.sleep
    # Service Bus 송신자. None이면(pause·로컬) 동의 명령은 inbox에만 남고 job-wake가 처리한다.
    bus: BusSender | None = None
    # 분석가 계산 도구: "foundry"(code_interpreter, 기본) 또는 "sandbox"(ACA Sandbox의 run_python).
    analyst_code_runtime: str = "foundry"
    # 동의 삭제가 `sandbox:<id>` 대상을 지울 때 쓰는 SandboxRunner. None이면 그 항목은 실패로 남는다.
    sandbox: Any | None = None

    def key(self) -> bytes:
        return self.pseudonym_key() if callable(self.pseudonym_key) else self.pseudonym_key


class Conflict(RuntimeError):
    """etag 경합이 계속돼 문서를 고치지 못했다."""


def update_doc(
    store: DocumentStore,
    container: str,
    item_id: str,
    partition_key: str,
    mutate: Callable[[dict[str, Any]], Any],
    attempts: int = 5,
) -> dict[str, Any] | None:
    """읽기-수정-조건부 교체. mutate가 False를 돌려주면 쓰지 않는다. 문서가 없으면 None."""
    for _ in range(attempts):
        doc = store.read(container, item_id, partition_key)
        if doc is None:
            return None
        if mutate(doc) is False:
            return doc
        if store.replace(container, doc, doc.get("_etag")):
            return doc
    raise Conflict(f"{container}/{item_id}: 동시 수정 충돌")


def raw_container(consent_id: str) -> str:
    return f"consent-{consent_id}"


class StoreCache:
    """의미 분류 캐시(Cosmos classifications, pk=/id). 키는 가명·정규화 적요의 해시다."""

    def __init__(self, store: DocumentStore, container: str = CLASSIFICATION_CONTAINER) -> None:
        self._store, self._container = store, container

    def get(self, key: str) -> dict[str, Any] | None:
        return self._store.read(self._container, key, key)

    def put(self, key: str, entry: dict[str, Any]) -> None:
        self._store.upsert(self._container, {**entry, "id": key})


def save_document(deps: Deps, payload: dict[str, Any]) -> dict[str, Any]:
    container = payload["container"]
    if container not in CONTAINERS:
        raise ValueError(f"허용되지 않은 컨테이너: {container}")
    deps.store.upsert(container, payload["document"])
    return {"id": payload["document"]["id"]}


def schedule_lifecycle(deps: Deps, doc: dict[str, Any]) -> None:
    """동의 수명주기(만료 타이머·갱신 안내·삭제)를 동의 문서와 같은 쓰기로 건다.

    타이머의 원천은 `lifecycle.wake_at`이다(스펙 5.5). job-wake가 만기를 찾아 동의 상태 기계를 깨운다.
    """
    deps.raw.open_container(doc["raw_container"])
    doc["lifecycle"] = new_lifecycle(datetime.fromisoformat(doc["expires_at"]))
    deps.store.upsert("consents", doc)


def _discard_unscheduled(deps: Deps, doc: dict[str, Any]) -> None:
    """수명주기를 못 건 동의를 거둔다. 활동 재시도는 새 동의를 만들므로 제공기관 동의와 빈 원천 컨테이너를 남기지 않는다.

    정리 실패는 문서(`void_cleanup`)에만 남기고 원래 예외를 올린다.
    """
    # 무효 동의는 깨우지 않는다.
    doc.pop("lifecycle", None)
    cleanup: dict[str, str] = {}
    try:
        cleanup["provider"] = deps.mock.revoke(doc["consent_id"])
    except Exception as e:  # noqa: BLE001 - 정리 실패가 원래 실패를 가리지 않게 한다
        cleanup["provider"] = f"error: {type(e).__name__}"
    try:
        cleanup["raw"] = "deleted" if deps.raw.delete_container(doc["raw_container"]) else "absent"
    except Exception as e:  # noqa: BLE001
        cleanup["raw"] = f"error: {type(e).__name__}"
    doc["void_cleanup"] = cleanup
    try:
        deps.store.upsert("consents", doc)
    except Exception:  # noqa: BLE001, S110 - 수명주기 쓰기가 실패했으면 문서가 없고, 없는 동의는 깨우지 않는다
        pass


def _product(payload: Mapping[str, Any]) -> UsdProduct:
    """활동 입력의 상품 태그. 태그가 없거나 다르면 거부한다."""
    return UsdProduct.model_validate({k: payload[k] for k in UsdProduct.model_fields if k in payload})


def request_consent(deps: Deps, payload: dict[str, Any]) -> dict[str, Any]:
    product = _product(payload)
    meta = product.model_dump()
    scopes = list(CONSENT_SCOPES)
    purpose = "Working capital loan assessment"
    grant = deps.mock.create_consent(payload["applicant_id"], scopes, purpose, CONSENT_TTL_DAYS, product=product)
    if not is_usd(grant):
        # 활동 재시도는 새 동의를 만든다. 쓰지 않을 제공기관 동의는 남기지 않는다(정리 실패는 원래 오류를 가리지 않는다).
        try:
            deps.mock.revoke(grant["consent_id"])
        except Exception:  # noqa: BLE001, S110
            pass
        raise ValueError("Origination consent product mismatch")
    consent_id = grant["consent_id"]
    doc = {
        **meta,
        "id": consent_id,
        "consent_id": consent_id,
        "application_id": payload["application_id"],
        "applicant_id": payload["applicant_id"],
        "scopes": scopes,
        "purpose": purpose,
        "granted_at": deps.clock().isoformat(),
        "expires_at": grant["expires_at"],
        "status": "granted",
        "raw_container": raw_container(consent_id),
        "foundry_conversations": [],
        "event_published": False,
        "event_error": None,
    }
    try:
        schedule_lifecycle(deps, doc)
    except Exception as e:
        # 수명주기를 못 건 동의(원천 컨테이너·문서 쓰기 실패)는 쓰지 않는다(fail-closed).
        doc["status"] = "void"
        doc["lifecycle_error"] = safe_error(e)
        _discard_unscheduled(deps, doc)
        raise
    # 예약까지 끝난 동의만 알린다. 알림 결과는 문서에 다시 남긴다.
    if deps.events is None:
        doc["event_error"] = "servicebus_disabled"
    else:
        message = {
            **meta,
            "type": EVENT_CONSENT_GRANTED,
            "consent_id": consent_id,
            "application_id": payload["application_id"],
            "scopes": scopes,
            "expires_at": grant["expires_at"],
        }
        try:
            deps.events.publish(TOPIC_CONSENT, message, f"{EVENT_CONSENT_GRANTED}:{consent_id}")
            doc["event_published"] = True
        except Exception as e:  # noqa: BLE001 - 알림 실패가 동의 자체를 무효로 하지 않는다
            doc["event_error"] = safe_error(e)
    outcome = {"event_published": doc["event_published"], "event_error": doc["event_error"]}
    try:
        # 수명주기 처리기가 이미 쓴 필드를 덮지 않게 알림 결과만 바꾼다.
        update_doc(deps.store, "consents", consent_id, consent_id, lambda stored: stored.update(outcome))
    except Exception:  # noqa: BLE001, S110 - 알림 기록 실패가 예약까지 끝난 동의를 무효로 하지 않는다
        pass
    return {**meta, "consent_id": consent_id, "token": grant["token"], "scopes": scopes, "expires_at": grant["expires_at"]}


class ConsentEnded(RuntimeError):
    """데이터 조립 중 동의가 끝났다(철회·만료). 방금 쓴 원천 데이터를 지우고 여정을 멈춘다."""


def put_consent_raw(deps: Deps, cid: str, name: str, value: Any) -> None:
    container = raw_container(cid)

    def begin(doc: dict) -> None:
        if doc.get("status") != "granted":
            raise ConsentEnded(cid)
        doc["raw_write_count"] = doc.get("raw_write_count", 0) + 1
        doc["raw_repair_generation"] = doc.get("raw_repair_generation", 0) + 1

    if update_doc(deps.store, "consents", cid, cid, begin) is None:
        raise ConsentEnded(cid)
    try:
        deps.raw.put_json(container, name, value)
    except Exception:
        _drop_if_consent_ended(deps, cid, container)
        raise

    def acknowledge(doc: dict) -> bool | None:
        if doc.get("status") != "granted":
            return False
        doc["raw_write_count"] -= 1

    doc = update_doc(deps.store, "consents", cid, cid, acknowledge)
    if not doc or doc.get("status") != "granted":
        _drop_if_consent_ended(deps, cid, container)
        raise ConsentEnded(cid)


def assemble_data(deps: Deps, payload: dict[str, Any]) -> dict[str, Any]:
    consent_id = payload["consent_id"]
    product = _product(payload)
    result = assemble(
        payload["application_id"],
        scopes=payload["scopes"],
        token=payload["token"],
        api=deps.mock,
        product=product,
    )
    container = raw_container(consent_id)
    for source, raw in result.data.items():
        put_consent_raw(deps, consent_id, f"{source}.json", raw)
    _drop_if_consent_ended(deps, consent_id, container)
    return result.report


def _drop_if_consent_ended(deps: Deps, consent_id: str, container: str) -> None:
    """쓰기 뒤에 확인한다. 삭제는 동의를 먼저 끝남으로 표시하므로, 조립 중 삭제가 끝났다면 여기서 보인다."""
    consent = deps.store.read("consents", consent_id, consent_id)
    if consent is None or consent.get("status") not in ENDED_CONSENT:
        return
    from journey.consent import start_raw_repair

    start_raw_repair(deps, consent_id, container)
    raise ConsentEnded(f"데이터 조립 중 동의가 끝났습니다: {consent_id}")


class _TargetResult(Protocol):
    conversations: list[str]


_Result = TypeVar("_Result", bound=_TargetResult)


def run_consent_agent(
    deps: Deps, consent_id: str, agent: Callable[..., _Result], ctx: Any, **settings: str,
) -> _Result:
    """Fence this delivery before I/O and register targets before data is sent; the attempt always drops its fence."""
    if deps.agents is None:
        return agent(ctx, runner=None, **settings)
    run_id = uuid4().hex

    def begin(doc: dict) -> None:
        if doc.get("status") != "granted":
            raise ConsentEnded(consent_id)
        doc.setdefault("assessment_runs", []).append(run_id)
        doc.setdefault("assessment_run_meta", {})[run_id] = {"started_at": deps.clock().isoformat(),
                                                             "targets": "registered"}

    if update_doc(deps.store, "consents", consent_id, consent_id, begin) is None:
        raise ConsentEnded(consent_id)

    def register(conversation_id: str, container_ids: list[str]) -> None:
        _register_targets(deps, consent_id, conversation_id, container_ids)

    def checkpoint(conversations: list[str], containers: list[dict[str, Any]], enumerated: bool) -> None:
        # Every target was registered before its /responses call, so enumeration no longer gates the fence.
        _remember_foundry(deps, consent_id, conversations, containers, run_id=run_id, final=False)

    try:
        result = agent(ctx, runner=deps.agents, checkpoint=checkpoint, register=register, **settings)
    except BaseException:
        _release_fence(deps, consent_id, run_id)
        raise
    try:
        doc = _record_foundry(deps, consent_id, result.conversations, getattr(result, "containers", []),
                              run_id=run_id, final=True)
    except Exception as e:  # noqa: BLE001 - targets are already registered; the stale-fence release covers the fence
        log.warning("fence_release_deferred %s", type(e).__name__)
        return result
    _settle_foundry(deps, consent_id, doc, run_id)
    return result


def _register_targets(deps: Deps, consent_id: str, conversation_id: str, container_ids: list[str]) -> None:
    """Record targets before any data is sent. An ended consent records nothing."""
    def mutate(doc: dict) -> bool | None:
        if doc.get("status") != "granted":
            raise ConsentEnded(consent_id)
        known = doc.setdefault("foundry_conversations", [])
        saved = doc.setdefault("foundry_containers", [])
        ids = {c["id"] for c in saved}
        changed = False
        if conversation_id and conversation_id not in known:
            known.append(conversation_id)
            changed = True
        for cid in container_ids:
            if cid not in ids:
                saved.append({"id": cid, "deleted": False})
                ids.add(cid)
                changed = True
        return None if changed else False

    if update_doc(deps.store, "consents", consent_id, consent_id, mutate) is None:
        raise ConsentEnded(consent_id)


def _release_fence(deps: Deps, consent_id: str, run_id: str) -> None:
    """Drop this attempt's fence on the exception path. Never masks the attempt's own exception."""
    try:
        doc = _record_foundry(deps, consent_id, [], [], run_id=run_id, final=True)
    except Exception as e:  # noqa: BLE001 - the stale-fence release covers an unreleased fence
        log.warning("fence_release_deferred %s", type(e).__name__)
        return
    try:
        _settle_foundry(deps, consent_id, doc, run_id)
    except ConsentEnded:
        pass
    except Exception as e:  # noqa: BLE001 - the fence is released; the repair timer retries the deletion
        log.warning("foundry_repair_deferred %s", type(e).__name__)


def _remember_foundry(
    deps: Deps, consent_id: str, conversations: list[str], containers: list[dict[str, Any]], *,
    run_id: str | None = None, final: bool = True,
) -> None:
    """Record targets (`deleted` only moves False→True); a finished attempt (final) drops its own fence."""
    if not conversations and not containers and run_id is None:
        return
    doc = _record_foundry(deps, consent_id, conversations, containers, run_id=run_id, final=final)
    _settle_foundry(deps, consent_id, doc, run_id)


def _record_foundry(
    deps: Deps, consent_id: str, conversations: list[str], containers: list[dict[str, Any]], *,
    run_id: str | None, final: bool,
) -> dict[str, Any] | None:
    def mutate(consent: dict[str, Any]) -> bool | None:
        known = consent.setdefault("foundry_conversations", [])
        saved = consent.setdefault("foundry_containers", [])
        changed = False
        for c in conversations:
            if c not in known:
                known.append(c)
                changed = True
        by_id = {c["id"]: c for c in saved}
        for c in containers:
            entry = by_id.get(c["id"])
            if entry is None:
                by_id[c["id"]] = dict(c)
                saved.append(by_id[c["id"]])
                changed = True
            elif c.get("deleted") and not entry.get("deleted"):
                entry["deleted"] = True
                changed = True
        runs = consent.get("assessment_runs", [])
        if final and run_id in runs:
            runs.remove(run_id)
            consent.get("assessment_run_meta", {}).pop(run_id, None)
            changed = True
        if not changed:
            return False
        if consent.get("status") in ENDED_CONSENT:
            # Late targets, or a fence that held a deletion incomplete, reopen the ended consent's deletion.
            notices = consent.get("notices", [])
            prior = [n for n in notices if n["kind"] == "deletion"]
            if prior:
                consent.setdefault("superseded_deletion_notices", []).extend(prior)
                consent["notices"] = [n for n in notices if n["kind"] != "deletion"]
            consent.update(foundry_repair_pending=True, deletion_complete=False,
                           foundry_generation=consent.get("foundry_generation", 0) + 1)

    return update_doc(deps.store, "consents", consent_id, consent_id, mutate)


def _settle_foundry(deps: Deps, consent_id: str, doc: dict[str, Any] | None, run_id: str | None) -> None:
    if doc is None and run_id:
        raise ConsentEnded(consent_id)
    if doc and doc.get("status") in ENDED_CONSENT:
        if doc.get("foundry_repair_pending"):
            from journey.consent import repair_foundry
            repair_foundry(deps, doc)
        if run_id:
            raise ConsentEnded(consent_id)


def _semantic(
    deps: Deps, profile: UsdProfile, txns: list[UsdTransaction], consent_id: str
) -> tuple[dict[str, Any] | None, dict[str, Category], dict[str, str]]:
    """(분류 기록, 부채 override, 출금 거래별 의미 라벨). Decision이 없으면 규칙만 쓴다."""
    if deps.decider is None:
        return None, {}, {}
    # try 밖에서 읽는다. 키 로드 실패는 규칙 분류로 넘기지 않고 단계를 실패시킨다.
    key = deps.key()
    fallback = (
        LlmFallback(deps.agents, deps.classifier_model, register=partial(_register_targets, deps, consent_id))
        if deps.agents is not None
        else None
    )
    try:
        result = classify_unresolved(
            txns,
            industry=profile.industry,
            mask=build_pseudonymizer(key, profile, txns).mask,
            decider=deps.decider,
            fallback=fallback,
            cache=deps.cache,
        )
    except ConsentEnded:
        raise
    except Exception as e:  # noqa: BLE001 - 의미 분류 실패는 규칙 분류만으로 진행한다
        return {"error": safe_error(e)}, {}, {}
    finally:
        if fallback is not None:
            _remember_foundry(deps, consent_id, fallback.conversations, [])
    return result.record(), result.overrides, result.labels


def underwrite(deps: Deps, payload: dict[str, Any]) -> dict[str, Any]:
    product = _product(payload)
    container = raw_container(payload["consent_id"])

    def read(source):
        return deps.raw.get_json(container, f"{source}.json")

    profile = UsdProfile.model_validate(read("profile"))
    txns = _USD_TRANSACTIONS.validate_python(read("transactions"))
    filings = _USD_FILINGS.validate_python(read("tax") or [])
    pg = _USD_PG.validate_python(read("pg") or [])
    market = read("marketplace")
    store = None if market is None else UsdMarketplace.model_validate(market)
    classification, overrides, labels = _semantic(deps, profile, txns, payload["consent_id"])
    result = compute_usd_underwriting(
        payload["application_id"],
        profile,
        txns,
        filings,
        as_of=date.fromisoformat(payload["as_of"]),
        requested_amount_cents=payload["requested_amount_cents"],
        requested_tenor_months=payload["requested_tenor_months"],
        overrides=overrides,
        semantic_labels=labels,
        pg_settlements=pg,
        marketplace=store,
    )
    return {
        **product.model_dump(),
        "features": result.features.model_dump(mode="json"),
        "signals": result.signals,
        "flags": list(result.flags),
        "monthly": result.monthly,
        "expense_breakdown": result.expense_breakdown,
        "expense_monthly": result.expense_monthly,
        "settlement_profile": None,
        "classification": classification,
        "category_overrides": {k: v.value for k, v in overrides.items()},
        "pg_ledger": result.pg_ledger,
        "marketplace": result.marketplace,
    }


def evaluate_policy(deps: Deps, features: dict[str, Any]) -> dict[str, Any]:
    return deps.policy.decide(features)


def assess_credit(deps: Deps, payload: dict[str, Any]) -> dict[str, Any]:
    if deps.agents is None:
        record = {"error": "agents_disabled"}
        return {"assessment": None, "flags": [FLAG_ASSESSMENT_UNAVAILABLE], "record": record,
                "attempt": summarize_attempt(record, passed=False)}
    uw = payload["underwriting"]
    product = _product(uw)
    if product != _product(uw["features"]) or product != _product(payload["policy"]):
        raise ValueError("Mismatched assessment evidence")
    # 태그 없는 요청은 받되, 태그가 있으면 USD여야 한다.
    if has_foreign_money(payload) or (UsdProduct.model_fields.keys() & payload.keys() and not is_usd(payload)):
        raise ValueError("Mismatched assessment request")
    container = raw_container(payload["consent_id"])
    profile = UsdProfile.model_validate(deps.raw.get_json(container, "profile.json"))
    txns = _USD_TRANSACTIONS.validate_python(deps.raw.get_json(container, "transactions.json"))
    overrides = uw.get("category_overrides") or {}
    ctx = UnderwritingContext(
        application_id=payload["application_id"],
        features=uw["features"],
        signals=uw["signals"],
        flags=tuple(uw.get("flags", [])),
        monthly=uw["monthly"],
        policy=payload["policy"],
        classification=(uw.get("classification") or {}).get("metrics"),
        transactions=txns,
        categories={t.txn_id: overrides.get(t.txn_id) or classify(t).value for t in txns},
        mask=build_pseudonymizer(deps.key(), profile, txns).mask,
        settlement=uw.get("pg_ledger"),
        marketplace=uw.get("marketplace"),
    )
    code_runtime = getattr(deps, "analyst_code_runtime", "foundry")
    result = run_consent_agent(deps, payload["consent_id"], assess, ctx,
                               analyst_model=deps.analyst_model, reviewer_model=deps.reviewer_model,
                               **({} if code_runtime == "foundry" else {"analyst_code_runtime": code_runtime}))
    return {
        "assessment": result.assessment.model_dump(mode="json") if result.assessment else None,
        "flags": result.flags,
        "record": result.record,
        "attempt": summarize_attempt(result.record, passed=result.assessment is not None),
    }


def register_monitoring(deps: Deps, payload: dict[str, Any]) -> dict[str, Any]:
    """승인된 대출을 사후 모니터링 대상으로 등록한다. 기준선은 심사 시점 특성·월별 흐름에서 만든다."""
    loan_id = payload["application_id"]
    profile = deps.raw.get_json(raw_container(payload["consent_id"]), "profile.json")
    if profile is None:
        raise RuntimeError(f"원천 프로필 없음: {payload['consent_id']}")
    product = _product(payload)
    uw = payload["underwriting"]
    if not is_usd(profile) or not is_usd(uw["features"]):
        raise ValueError("Registration sources do not match the loan product")
    application = deps.store.read("applications", loan_id, loan_id) or {}
    decision = application.get("officer_decision") or {}
    if (application.get("status") != "approved" or not is_usd(application)
            or not is_usd(decision) or decision.get("decision") != "approve"
            or not decision.get("officer_id") or decision.get("at") != payload["decided_at"]
            or decision.get("amount_cents") != payload["amount_cents"]
            or application["applicant_id"] != payload["applicant_id"]
            or application["requested_tenor_months"] != payload["tenor_months"]
            or (application.get("consent") or {}).get("consent_id") != payload["consent_id"]):
        raise ValueError("Loan registration does not match saved officer approval")
    validate_usd_evidence(uw)
    parsed = UsdProfile.model_validate(profile)
    if (payload["decision"] != "approve" or parsed.applicant_id != payload["applicant_id"]
            or uw["features"]["application_id"] != loan_id):
        raise ValueError("Invalid approved loan registration")
    usd_installments(date.fromisoformat(payload["decided_at"][:10]), payload["amount_cents"], payload["tenor_months"])
    terms = {
        **product.model_dump(), "amount_cents": payload["amount_cents"], "baseline": usd_baseline(uw),
        "approval_basis": approval_basis(application.get("policy") or {}, uw["features"]),
    }
    deps.store.create_if_absent(
        LOANS_CONTAINER,
        {
            "id": loan_id,
            "loan_id": loan_id,
            "application_id": loan_id,
            "applicant_id": payload["applicant_id"],
            "industry": parsed.industry,
            "underwriting_consent_id": payload["consent_id"],
            "decision": payload["decision"],
            **terms,
            "tenor_months": payload["tenor_months"],
            "approved_at": payload["decided_at"],
            "monitoring": None,
            "auto_adjust": application.get("auto_adjust"),
            "updated_at": deps.clock().isoformat(),
        },
    )
    saved = deps.store.read(LOANS_CONTAINER, loan_id, loan_id)
    if not saved or not is_usd(saved) or any((
        saved["amount_cents"] != payload["amount_cents"], saved["tenor_months"] != payload["tenor_months"],
        saved["applicant_id"] != payload["applicant_id"], saved["underwriting_consent_id"] != payload["consent_id"],
        saved["approved_at"] != payload["decided_at"],
    )):
        raise ValueError("Conflicting loan registration")
    return {"loan_id": loan_id}


class PurposeEndDeferred(RuntimeError):
    """대기 기록 뒤 전송 또는 대기 해제가 실패했다. 복구 타이머가 이어서 처리한다."""

    def __init__(self, error: Exception):
        self.error_type = type(error).__name__
        super().__init__(self.error_type)


def _purpose_end_command(consent: dict, pending: dict) -> UsdConsentCommand:
    return UsdConsentCommand(
        **_product(consent).model_dump(), consent_id=consent["id"], action="purpose_end",
        purpose=pending["purpose"], requested_by=pending["requested_by"], delete_at=pending["delete_at"],
    )


def checkpoint_purpose_end(deps: Deps, consent_id: str, purpose: str, requested_by: str,
                           *, requested_at: str | None = None) -> bool:
    """최초 기한을 먼저 기록한다. 이후의 inbox 기록 장애는 타이머에서 복구할 수 있다."""
    requested = datetime.fromisoformat(requested_at) if requested_at is not None else deps.clock()
    wanted = requested + timedelta(days=PURPOSE_END_GRACE_DAYS)

    def checkpoint(doc: dict) -> bool | None:
        if doc.get("status") != "granted":
            return False
        command = _purpose_end_command(doc, {"purpose": purpose, "requested_by": requested_by, "delete_at": wanted})
        deadline = wanted
        if prior := doc.get("purpose_end"):
            deadline = min(deadline, datetime.fromisoformat(prior["delete_at"]))
        pending = doc.get("purpose_end_pending")
        if pending and _purpose_end_command(doc, pending).delete_at <= deadline:
            return False
        doc["purpose_end_pending"] = {
            "purpose": command.purpose, "requested_by": command.requested_by, "delete_at": deadline.isoformat(),
        }

    consent = update_doc(deps.store, "consents", consent_id, consent_id, checkpoint)
    return consent is not None and consent.get("status") == "granted"


def send_purpose_end(deps: Deps, consent_id: str, purpose: str, requested_by: str,
                     *, requested_at: str | None = None) -> str | None:
    if not checkpoint_purpose_end(deps, consent_id, purpose, requested_by, requested_at=requested_at):
        return None
    try:
        return retry_purpose_end(deps, consent_id)
    except Exception as exc:
        raise PurposeEndDeferred(exc) from None


def retry_purpose_end(deps: Deps, consent_id: str) -> str | None:
    """발송 직전 동의를 다시 읽는다. 타이머는 저장된 명령만 보내며 기한을 새로 계산하지 않는다.

    명령은 inbox(`consent_commands`)에 먼저 남기고 대기를 푼다. 버스 전송은 빠른 처리용이라 실패해도
    inbox에 남은 명령을 job-wake가 처리한다(스펙 5.5b).
    """
    consent = deps.store.read("consents", consent_id, consent_id)
    if not consent or not (pending := consent.get("purpose_end_pending")):
        return None
    ended = consent.get("status") in ENDED_CONSENT
    delete_at = None
    if not ended:
        if consent.get("status") != "granted":
            return None
        command = _purpose_end_command(consent, pending)
        delete_at = command.delete_at.isoformat()
        doc = inbox_doc({**command.model_dump(mode="json", exclude_none=True), "delete_at": delete_at}, deps.clock())
        deps.store.create_if_absent(INBOX_CONTAINER, doc)
        if deps.bus is not None:
            try:
                deps.bus.send(envelope_for(doc))
            except Exception as exc:  # noqa: BLE001 - inbox에 남았으니 job-wake가 처리한다
                log.warning("목적 종료 명령 전송 실패(inbox 대기) reason=%s", type(exc).__name__)

    def clear(doc: dict) -> bool | None:
        if doc.get("purpose_end_pending") != pending or (ended and doc.get("status") not in ENDED_CONSENT):
            return False
        del doc["purpose_end_pending"]

    update_doc(deps.store, "consents", consent_id, consent_id, clear)
    return delete_at


def end_consent_purpose(deps: Deps, payload: dict[str, Any]) -> dict[str, Any]:
    """거절·미결·실패로 끝난 신청의 심사 동의 목적을 종료한다. 철회 이벤트 경로와 섞이지 않게 application_id는 싣지 않는다."""
    consent_id = payload["consent_id"]
    return {"consent_id": consent_id,
            "delete_at": send_purpose_end(deps, consent_id, payload["purpose"], "system:journey",
                                          requested_at=payload.get("requested_at"))}


ACTIVITIES: dict[str, Callable[[Deps, Any], Any]] = {
    f.__name__: f
    for f in (
        save_document,
        request_consent,
        assemble_data,
        underwrite,
        evaluate_policy,
        assess_credit,
        register_monitoring,
        end_consent_purpose,
    )
}
