"""콘솔 경로가 공유하는 타입과 앱별 의존성."""

import hashlib
import json
import logging
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from urllib.parse import quote

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from agents.pretranslate import RawScope
from console.auth import Principal, verify_csrf
from console.customer import parse_requested_usd_cents
from console.i18n import _
from console.monitoring import MonitoringStore
from console.ops import OpsStore
from console.privacy import PrivacyStore
from console.system_service import SystemHealth
from console.translate import PageTexts
from console.views import RawStore
from journey.models import KST, UsdStartRequest
from journey.validation import REREVIEW_ERRORS
from shared.contracts import USD_V1
from shared.product_context import is_usd, product_tags
from shared.sellers import USD_SCENE_SELLER_IDS

START_QUEUE = "applications-start"
RESTRUCTURE_QUEUE = "restructure-decisions"
MAX_CHAT_BYTES = 128 * 1024
CSRF_HEADER = "X-CSRF-Token"
mt_log = logging.getLogger("console.translate")
LIST_LIMIT = 50
# 홈 통계가 읽는 최신 신청 상한. 넘으면 화면이 "최근 N건 기준"으로 표시한다.
STATUS_LIMIT = 5000
DEMO_APPLICANTS = USD_SCENE_SELLER_IDS
# 업체 선택·새 신청 목록에는 심사·사후 시연 장면이 있는 업체만 보인다. 나머지도 직접 주소와 신청 검증에서는 받는다.
SCENE_APPLICANTS = tuple(a for a in DEMO_APPLICANTS if a in {
    "seller-snackbox-22", "seller-campgear-23", "seller-teahouse-24", "seller-knitroom-04", "seller-leather-14",
    "seller-tint-17", "seller-phonecase-25", "seller-popup-29", "seller-toyland-26", "seller-vitamin-27",
    "seller-golfgear-28", "seller-gearstore-06", "seller-linen-10", "seller-dailylook-01", "seller-tangerine-15",
    "seller-petcare-16"})
# 큐로 보낸 작업이 반영될 때까지 결과 화면을 짧게 다시 읽는다(최대 WATCH_LIMIT회).
WATCH_LIMIT = 12
DECISION_ERRORS = {
    "invalid_payload": "The input format is invalid.",
    "reason_required": "Enter a reason.",
    "override_required": "The policy result is decline. Approving requires override confirmation.",
    "amount_required": "Enter the approved amount.",
    "amount_exceeds_policy": "The approved amount exceeds the policy limit.",
    "amount_exceeds_request": "The approved amount exceeds the requested amount.",
    "conditional_retired": "Conditional approval is no longer used. Choose approve or decline.",
    **REREVIEW_ERRORS,
}


class ApplicationStore(Protocol):
    def for_applicant(self, applicant_id: str) -> list[dict[str, Any]]: ...

    def list_recent(self, limit: int) -> list[dict[str, Any]]: ...

    def list_status_rows(self) -> list[dict[str, Any]]: ...

    def get(self, application_id: str) -> dict[str, Any] | None: ...


class QueueSender(Protocol):
    def send(self, queue: str, message: dict[str, Any]) -> None: ...


class Paused(HTTPException):
    """일시정지(Service Bus 꺼짐) 중 쓰기 요청. 동의 명령은 inbox에 남기므로 예외다(스펙 5.5b)."""

    def __init__(self) -> None:
        super().__init__(503, _("The system is paused. Please try again later."))


class TranslationReader(Protocol):
    def for_owner(self, owner: str, lang: str) -> dict[str, str]: ...


def _new_application_id() -> str:
    return f"app-{datetime.now(KST):%Y%m%d}-{secrets.token_hex(3)}"


def _new_grievance_id() -> str:
    return f"grv-{secrets.token_hex(6)}"


@dataclass
class ConsoleDeps:
    store: ApplicationStore
    raw: RawStore
    queue: QueueSender
    pseudonym_key: bytes
    new_application_id: Callable[[], str] = field(default=_new_application_id)
    # 데모 모드(Easy Auth 끔): 운영자 IP 허용 목록만 남고 모든 요청을 이 주체로 처리한다.
    demo_principal: Principal | None = None
    # 데모 모드의 장면용 로그인 화면(/login). 인증이 아니며 결정 기록 주체는 그대로 demo_principal이다(ADR-007).
    demo_login: bool = False
    # 데모 로그인 비밀번호(CONSOLE_DEMO_PASSWORD). 데모 로그인을 켜면 필수이며, 없으면 콘솔이 로그인과 화면을 503으로 닫습니다.
    demo_password: str | None = None
    monitoring: MonitoringStore | None = None
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(KST))
    privacy: PrivacyStore | None = None
    new_grievance_id: Callable[[], str] = field(default=_new_grievance_id)
    ops: OpsStore | None = None
    # 심사역 결정 채팅(agents.officer_chat.OfficerChat). 없으면 결정 탭에 "채팅을 쓸 수 없습니다"만 보인다.
    chat: Any | None = None
    # 화면 언어로 데이터 기계 번역(agents.translator.Translator). 없으면 카탈로그에 있는 데이터만 화면 언어로 바뀐다.
    translator: Any | None = None
    # 오케스트레이터가 미리 번역해 둔 문구(translations 컨테이너). 없으면 렌더 때 저장 번역을 쓰지 않는다.
    translations: TranslationReader | None = None
    usd_origination_enabled: bool = False
    # /system 화면의 조회 서비스(console.system_azure.build_system). MONITOR_WORKSPACE_ID·MONITOR_SCOPE가 없으면 None이다.
    system: SystemHealth | None = None


def state_tag(*docs: Any) -> str:
    """문서 상태의 짧은 지문. 큐 처리 전후로 값이 바뀌었는지만 본다."""
    body = json.dumps(docs, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha1(body.encode()).hexdigest()[:12]


def watch_url(request: Request, path: str, tag: str) -> str | None:
    """?since=<보낼 때 지문>이 지금 지문과 같으면 아직 반영 전이다. 다음 확인 URL을 돌려준다."""
    since = request.query_params.get("since")
    try:
        n = int(request.query_params.get("n", "0"))
    except ValueError:
        n = WATCH_LIMIT
    if not since or since != tag or n >= WATCH_LIMIT:
        return None
    return f"{path}?since={quote(since, safe='')}&n={n + 1}"


def retry_url(request: Request, path: str, limit: int) -> str | None:
    """문서가 아직 없는 화면의 다음 새로 고침 URL. ?n=으로 횟수를 세어 limit회 뒤에는 멈춘다(없는 ID를 끝없이 읽지 않게)."""
    try:
        n = int(request.query_params.get("n", "0"))
    except ValueError:
        n = limit
    return None if n >= limit else f"{path}?n={n + 1}"


def _int(text: str) -> int | None:
    cleaned = text.replace(",", "").strip()
    return int(cleaned) if cleaned.isascii() and cleaned.isdigit() else None


class BadBody(Exception):
    pass


@dataclass(frozen=True)
class Posted:
    """CSRF를 확인한 폼 POST: 로그인 주체와 폼 값."""

    user: Principal
    form: dict[str, str]


async def json_body(request: Request) -> dict[str, Any]:
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise HTTPException(415, "json required")
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_CHAT_BYTES:
            raise HTTPException(413, "body too large")
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise BadBody from e
    if not isinstance(parsed, dict):
        raise BadBody
    return parsed


def usd_or_404(doc: dict[str, Any] | None, what: str) -> dict[str, Any]:
    """화면은 USD 기록만 보여 준다. 태그 없는 기록과 통화가 섞인 기록은 없는 것으로 다룬다."""
    if doc is not None and is_usd(doc):
        return doc
    raise HTTPException(404, f"{what} not found")


def read_raw(load: Callable[[], Any], owner: str) -> tuple[Any, bool]:
    """원천 읽기 오류는 (None, False)로 돌려준다. 예외 종류만 기록한다."""
    try:
        return load(), True
    except Exception as e:  # noqa: BLE001
        mt_log.warning("raw unavailable for page texts owner=%s error=%s", owner, type(e).__name__)
        return None, False


class Render(Protocol):
    def __call__(self, name: str, user: Principal | None, status_code: int = 200, texts: PageTexts | None = None,
                 page_url: str | None = None, **ctx: Any) -> HTMLResponse: ...


@dataclass(frozen=True)
class RouteContext:
    deps: ConsoleDeps
    render: Render
    viewer: Callable[[Request], Principal]
    decider: Callable[[Request], Principal]
    customer: Callable[[Request], Principal]
    decider_form: Callable[[Request], Awaitable[Posted]]
    customer_form: Callable[[Request], Awaitable[Posted]]
    page_texts: Callable[[Any, str, RawScope], PageTexts]
    grant_script: Callable[[PageTexts, Principal | None], str]
    mt_filter: Callable[[str], Any]
    csrf_key: bytes

    def check_csrf_header(self, request: Request, user: Principal) -> None:
        if not verify_csrf(self.csrf_key, user.user_id, request.headers.get(CSRF_HEADER)):
            raise HTTPException(403, "invalid csrf token")

    def start(self, form: dict[str, str], source: str) -> UsdStartRequest:
        req = UsdStartRequest(**USD_V1.model_dump(), application_id=self.deps.new_application_id(),
                              applicant_id=form["applicant_id"].strip(), source=source,
                              requested_amount_cents=parse_requested_usd_cents(form["requested_amount_usd"]),
                              requested_tenor_months=_int(form["requested_tenor_months"]), submitted_at=self.deps.clock(),
                              auto_adjust_consent=source == "customer" and form.get("auto_adjust") == "on")
        # journey_version은 오케스트레이터 entry가 찍는 재생 게이트다. 큐 메시지 계약에는 넣지 않는다.
        exclude = {"journey_version"} if req.auto_adjust_consent else {"journey_version", "auto_adjust_consent"}
        self.deps.queue.send(START_QUEUE, req.model_dump(mode="json", exclude_none=True, exclude=exclude))
        return req

    def monitoring_store(self) -> MonitoringStore:
        if self.deps.monitoring is None:
            raise HTTPException(404, "monitoring not configured")
        return self.deps.monitoring

    def queue_servicing(self, queue: str, loan: dict[str, Any], message: BaseModel, **options: Any) -> None:
        data = message.model_dump(mode="json", **options)
        data.update(product_tags(loan))
        self.deps.queue.send(queue, data)
