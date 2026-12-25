"""심사역 콘솔(FastAPI + Jinja2 + htmx).

인증은 Container Apps 기본 인증(Easy Auth)이 맡고, 앱은 X-MS-CLIENT-PRINCIPAL의 앱 역할로 권한을 정한다.
결정·신규 신청·사후 재생·재조정 결정·동의 명령·이의제기는 큐 메시지로만 오케스트레이터에 전달한다
(콘솔은 Cosmos 읽기 전용). /apply·/borrower는 콘솔 역할 없이 셀러가 직접 신청하고 신청 현황·상환 플랜·
안내·동의·이의제기를 보는 고객 콘솔이다(데모라 로그인한 사용자가 고객을 고른다).
"""

import hashlib
import hmac
import json
import secrets
import time
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import parse_qs, quote, urlencode

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader
from pydantic import BeforeValidator
from starlette.concurrency import run_in_threadpool

from agents import usd_market_score as ms
from agents.monitoring import WEEKS
from agents.pretranslate import RawScope, active_scope, raw_container
from agents.runtime import GatewayBlocked, GatewayThrottled
from console import application_routes, borrower_routes, i18n, loan_routes, translate
from console.application_routes import (
    DECISION_MARK_SECONDS as DECISION_MARK_SECONDS,
    DECISION_QUEUE as DECISION_QUEUE,
    HOME_LIST_LIMIT as HOME_LIST_LIMIT,
)
from console.auth import (
    DEMO_LOGIN_ID,
    DEMO_SESSION_COOKIE,
    DEMO_SESSION_TTL_S,
    LOGIN_CSRF_COOKIE,
    LOGIN_CSRF_TTL_S,
    PRINCIPAL_HEADER,
    LoginThrottle,
    Principal,
    client_address,
    csrf_token,
    demo_login_key,
    demo_session_token,
    login_csrf_token,
    parse_principal,
    safe_next,
    verify_csrf,
    verify_demo_session,
    verify_login_csrf,
)
from console.borrower_routes import (
    APPLY_WAIT_LIMIT as APPLY_WAIT_LIMIT,
    BORROWER_PAGES as BORROWER_PAGES,
    CONSENT_COMMAND_QUEUE as CONSENT_COMMAND_QUEUE,
    GRIEVANCE_DECISION_QUEUE as GRIEVANCE_DECISION_QUEUE,
    GRIEVANCE_QUEUE as GRIEVANCE_QUEUE,
)
from console.dashboard import (
    display_usd,
    usd_tick,
    POLICY_DECISIONS,
    RECOMMENDATION_LABELS,
    ops_summary,
)
from console.i18n import _
from console.loan_routes import REPLAY_QUEUE as REPLAY_QUEUE
from console.monitoring import (
    ACTION_LABELS,
    MONITORING_FILTERS,
    MONITORING_LABELS,
    REPAYMENT_LABELS,
    SEVERITY_LABELS,
    TRIGGER_LABELS,
    autonomy_reason_label,
    installment_label,
    metric_label,
    stage_label,
)
from console.opinion import policy_cents_ids
from console.ops import (
    AXIS_LABELS,
    RECENT_RUN,
    STEP_LABELS,
    OpsStore,
    default_run,
    ops_view,
    run_options,
    scope_docs,
    segment_value,
    sorted_runs,
)
from console.privacy import DEMO_ACTIONS, LABEL_FILTERS
from console.route_context import (
    CSRF_HEADER as CSRF_HEADER,
    DECISION_ERRORS as DECISION_ERRORS,
    DEMO_APPLICANTS as DEMO_APPLICANTS,
    LIST_LIMIT as LIST_LIMIT,
    MAX_CHAT_BYTES as MAX_CHAT_BYTES,
    RESTRUCTURE_QUEUE as RESTRUCTURE_QUEUE,
    SCENE_APPLICANTS,
    START_QUEUE as START_QUEUE,
    WATCH_LIMIT as WATCH_LIMIT,
    ApplicationStore as ApplicationStore,
    BadBody,
    ConsoleDeps,
    Posted,
    QueueSender as QueueSender,
    RouteContext,
    TranslationReader as TranslationReader,
    json_body,
    mt_log,
    retry_url as retry_url,
    state_tag as state_tag,
    watch_url as watch_url,
)
from console.statuses import STATUS_LABELS as STATUS_LABELS
from console.statuses import status_labels_for
from console.system_service import SystemHealth
from console.system_view import flow_view, thresholds
from console.translate import MachineTranslation, PageTexts, mt_filters, page_scope, validate_texts
from console.views import reason_text
from journey.models import KST
from shared.money import format_usd
from shared.opinions import archived_reply, opinion_state, published_opinion
from shared.pseudonymize import Pseudonymizer
from shared.sellers import USD_CHANNEL_NAMES, USD_SELLERS

HERE = Path(__file__).parent
# 쿼리 문자열 "24"는 Literal[1, 24, 168]에 그대로 맞지 않아 int로 바꾼 뒤 1·24·168(7일)만 허용한다.
Hours = Annotated[Literal[1, 24, 168], BeforeValidator(int)]
MAX_FORM_BYTES = 16 * 1024
# 신청 상세(/applications/{id})의 모든 자동 새로 고침 주기.
DETAIL_REFRESH_SECONDS = 10
# 사후 모니터링(/loans/{id})의 요청 반영 대기 자동 새로 고침 주기.
MONITORING_REFRESH_SECONDS = 7
# 재생 진행 중 /loans/{id} 새로 고침 주기. 오케스트레이터가 주차마다 최소 3초(REPLAY_WEEK_SECONDS)를 쓰므로
# 감시 일지가 한두 주씩 늘어나는 모습이 보인다.
REPLAY_REFRESH_SECONDS = 3
# 감시 그래프 '마켓 점수' 범례 팝업의 계산 설명. 숫자는 채점 모듈 상수에서 바로 가져와 설명이 어긋나지 않게 한다.
MARKET_SCORE_RULES = {
    "cancel_per_pp": ms.CANCEL_PER_PP, "cancel_cap": ms.CANCEL_CAP,
    "returns_per_pp": ms.RETURNS_PER_PP, "returns_cap": ms.RETURNS_CAP,
    "rating_per_tenth": ms.RATING_PER_STAR // 10, "rating_cap": ms.RATING_CAP,
    "grade_per_step": ms.GRADE_PER_STEP, "grade_cap": ms.GRADE_CAP,
    "warning": ms.PENALTY_POINTS["warning"], "suspension": ms.PENALTY_POINTS["suspension"],
    "penalty_weeks": ms.PENALTY_DAYS // 7 + 1, "penalty_cap": ms.PENALTY_CAP,
    "major_share_pct": round(ms.MAJOR_SHARE * 100), "drop": ms.SCORE_DROP, "crash": ms.SCORE_CRASH,
}
HTMX_SRC = "https://unpkg.com/htmx.org@2.0.11/dist/htmx.min.js"
HTMX_SRI = "sha384-2OatzQy1H+Zd/IIrjr1TcuDGqLXeHhbooAyJY1KdQMKnr4LZ22k31GBLdYKHmVjg"
# form-action은 넣지 않는다: Easy Auth 세션 만료 시 로그인 리디렉션(login.microsoftonline.com)을 막는다.
CSP = (
    "default-src 'self'; script-src 'self' https://unpkg.com; style-src 'self'; "
    "img-src 'self' data:; frame-ancestors 'none'"
)


def _kst(value: Any) -> str:
    """ISO 시각을 KST 'YYYY-MM-DD HH:MM'으로 보인다. 읽을 수 없으면 원문 그대로."""
    if not isinstance(value, str):
        return "-" if value is None else str(value)
    try:
        d = datetime.fromisoformat(value)
    except ValueError:
        return value
    return (d.astimezone(KST) if d.tzinfo else d).strftime("%Y-%m-%d %H:%M")


def _templates() -> Environment:
    env = Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=True, extensions=["jinja2.ext.i18n"])
    env.install_gettext_callables(gettext=i18n.gettext, ngettext=lambda s, p, n: i18n.gettext(s if n == 1 else p),
                                  pgettext=i18n.pgettext, newstyle=True)
    env.filters["usd_cents"] = display_usd
    env.filters["usd_tick"] = usd_tick
    env.globals["reason_text"] = reason_text
    env.filters["policy_cents_ids"] = policy_cents_ids
    env.filters["usd_input"] = lambda cents: format_usd(cents)[1:].replace(",", "").removesuffix(".00") if type(cents) is int else ""
    env.filters["usd_seller"] = lambda s: USD_SELLERS[s].business_name if s in USD_SELLERS else s
    env.filters["channel"] = lambda s: USD_CHANNEL_NAMES.get(s, s)
    env.filters["kst"] = _kst
    env.filters["status_label"] = lambda s, withdrawal=None: i18n.label(status_labels_for(withdrawal), s)
    env.filters["path"] = lambda s: quote(str(s), safe="")
    env.filters["monitoring_label"] = lambda s: i18n.label(MONITORING_LABELS, s, "Not started")
    env.filters["severity_label"] = lambda s: i18n.label(SEVERITY_LABELS, s)
    env.filters["action_label"] = lambda s: i18n.label(ACTION_LABELS, s)
    env.filters["trigger_label"] = lambda s: i18n.label(TRIGGER_LABELS, s)
    env.filters["stage_label"] = stage_label
    env.filters["autonomy_reason"] = autonomy_reason_label
    env.filters["metric_label"] = metric_label
    env.filters["repayment_label"] = lambda s: i18n.label(REPAYMENT_LABELS, s)
    env.filters["seller_initial"] = lambda s: str(USD_SELLERS[s].business_name if s in USD_SELLERS else s)[:1]
    env.filters["recommendation_label"] = lambda s: i18n.label(RECOMMENDATION_LABELS, s)
    env.filters["opinion_state"] = opinion_state
    env.filters["archived_reply"] = archived_reply
    env.filters["published_opinion"] = published_opinion
    env.filters["policy_label"] = lambda s: i18n.gettext(POLICY_DECISIONS[s][0]) if s in POLICY_DECISIONS else s or "-"
    for name, labels in (LABEL_FILTERS | MONITORING_FILTERS).items():
        env.filters[name] = lambda s, labels=labels: i18n.label(labels, s)
    env.filters["installment_label"] = installment_label
    env.filters["segment_value"] = segment_value
    env.filters["pct"] = lambda v: f"{v * 100:.1f}%" if isinstance(v, int | float) else "-"
    env.filters["usd"] = lambda v: f"${v:,.4f}" if isinstance(v, int | float) else "-"
    env.filters["num"] = lambda v, d=1: f"{v:.{d}f}" if isinstance(v, int | float) else "-"
    env.globals.update(
        htmx_src=HTMX_SRC, htmx_sri=HTMX_SRI, demo_applicants=SCENE_APPLICANTS, demo_actions=DEMO_ACTIONS,
        monitoring_refresh_seconds=MONITORING_REFRESH_SECONDS, detail_refresh_seconds=DETAIL_REFRESH_SECONDS,
        replay_refresh_seconds=REPLAY_REFRESH_SECONDS, msr=MARKET_SCORE_RULES, replay_weeks=WEEKS,
        locale=i18n.current, lang_url=i18n.lang_url, languages=i18n.languages,
    )
    return env


async def _form(request: Request) -> dict[str, str]:
    if not request.headers.get("content-type", "").startswith("application/x-www-form-urlencoded"):
        raise HTTPException(415, "form required")
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_FORM_BYTES:
            raise HTTPException(413, "form too large")
    try:
        parsed = parse_qs(body.decode("utf-8"), keep_blank_values=True, max_num_fields=20, strict_parsing=False)
    except (UnicodeDecodeError, ValueError) as e:
        raise HTTPException(400, "bad form") from e
    return {k: v[0] for k, v in parsed.items()}


def _grant_script(grant: dict[str, Any]) -> str:
    body = json.dumps(grant, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return f'<script type="application/json" class="mt-grant">{body}</script>'


def create_app(deps: ConsoleDeps) -> FastAPI:
    app = FastAPI(title="AMA Lending officer console", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.deps = deps
    templates = _templates()
    machine = MachineTranslation(deps.translator) if deps.translator is not None else None
    templates.filters.update(mt_filters(machine, deps.pseudonym_key))
    templates.globals["mt_enabled"] = machine is not None
    # 배포 뒤 브라우저가 옛 mt.js를 쓰지 않도록 내용 해시를 쿼리로 붙인다.
    templates.globals["mt_js_version"] = hashlib.sha256((HERE / "static" / "mt.js").read_bytes()).hexdigest()[:10]
    # 레플리카가 여러 개여도 같은 토큰을 쓰도록 가명처리 키에서 파생한다.
    csrf_key = hmac.new(deps.pseudonym_key, b"console-csrf", hashlib.sha256).digest()
    login_key = demo_login_key(deps.pseudonym_key, deps.demo_password)
    login_throttle = LoginThrottle()
    login_on = deps.demo_principal is not None and deps.demo_login
    # 데모 로그인을 켰는데 비밀번호가 없으면 로그인과 모든 화면을 닫는다(fail-closed).
    login_closed = login_on and deps.demo_password is None
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    app.add_middleware(i18n.LocaleMiddleware)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if not request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def render(name: str, user: Principal | None, status_code: int = 200, texts: PageTexts | None = None,
               page_url: str | None = None, **ctx: Any) -> HTMLResponse:
        """page_url: 이 화면의 GET 주소. POST 결과로 그릴 때 언어 전환 링크가 POST 전용 경로(405)로 가지 않게 한다."""
        csrf = csrf_token(csrf_key, user.user_id) if user else ""

        def draw() -> str:
            return templates.get_template(name).render(user=user, csrf=csrf, demo=deps.demo_principal is not None,
                                                       demo_login=login_on,
                                                       origination_open=deps.usd_origination_enabled, **ctx)

        page = texts or PageTexts(Pseudonymizer(deps.pseudonym_key), allow_pending=False)
        with page_scope(page), i18n.page_url(page_url):
            html = draw()
        script = grant_script(page, user)
        if script:
            at = html.rfind("</body>")
            html = html + script if at < 0 else html[:at] + script + html[at:]
        return HTMLResponse(html, status_code=status_code)

    def grant_script(page: PageTexts, user: Principal | None) -> str:
        if not (page.requested and user and page.scope):
            return ""
        # 티켓은 이 화면의 언어(번역 대상 언어)에 묶는다. 다른 언어 화면에서 받은 티켓은 /i18n/translate가 거절한다.
        lang = i18n.current()
        tickets = {t: translate.mt_ticket(deps.pseudonym_key, user.user_id, page.scope, t, lang) for t in page.requested}
        title = i18n.gettext("Machine translation · original: %(t)s", t="")
        return _grant_script({"scope": page.scope, "tickets": tickets, "title": title})

    def stored_translations(owner: str) -> dict[str, str]:
        try:
            return deps.translations.for_owner(owner, i18n.current()) if deps.translations else {}
        except Exception:  # noqa: BLE001
            mt_log.warning("stored translations unavailable owner=%s", owner)
            return {}

    def mt_active(scope: RawScope, *, check_raw: bool = False) -> bool:
        try:
            if check_raw and not all(deps.raw.get_json(raw_container(cid), blob) is not None for cid, blob in scope):
                return False
            return bool(deps.privacy and active_scope(scope, deps.privacy.get_consent))
        except Exception as e:  # noqa: BLE001
            mt_log.warning("translation scope unavailable error=%s", type(e).__name__)
            return False

    def page_texts(raw: Any, owner: str, scope: RawScope) -> PageTexts:
        stored = stored_translations(owner)
        if raw is None:
            return PageTexts(Pseudonymizer(deps.pseudonym_key), stored, allow_pending=False)
        page = PageTexts.for_case(deps.pseudonym_key, raw.profile, raw.transactions, stored)
        page.scope, page.allow_pending = scope, mt_active(scope)
        return page

    def require_demo_session(request: Request) -> None:
        if login_closed:
            raise HTTPException(503, "demo password not configured")
        if verify_demo_session(login_key, request.cookies.get(DEMO_SESSION_COOKIE), int(deps.clock().timestamp())):
            return
        if request.headers.get("HX-Request"):
            raise HTTPException(401, "login required", headers={"HX-Redirect": "/login"})
        if request.method == "GET":
            target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
            raise HTTPException(303, "login required", headers={"Location": "/login?next=" + quote(target, safe="/")})
        raise HTTPException(401, "login required")

    def viewer(request: Request) -> Principal:
        if login_on:
            require_demo_session(request)
        user = deps.demo_principal or parse_principal(request.headers.get(PRINCIPAL_HEADER))
        if user is None:
            raise HTTPException(401, "login required")
        if not user.can_view:
            raise HTTPException(403, "console role required")
        return user

    def decider(request: Request) -> Principal:
        user = viewer(request)
        if not user.can_decide:
            raise HTTPException(403, "CreditOfficer or CreditManager role required")
        return user

    async def checked_form(request: Request, user: Principal) -> dict[str, str]:
        form = await _form(request)
        if not verify_csrf(csrf_key, user.user_id, form.get("csrf")):
            raise HTTPException(403, "invalid csrf token")
        return form

    # 폼 POST는 이벤트 루프에서 본문만 읽고(아래 의존성), 저장소·큐·화면 렌더는 동기 엔드포인트로 둬서
    # FastAPI가 스레드 풀에서 돌린다. 느린 Cosmos·Blob·Service Bus 호출이 워커의 다른 요청을 막지 않게 한다.
    async def decider_form(request: Request) -> Posted:
        user = decider(request)
        return Posted(user, await checked_form(request, user))

    def customer(request: Request) -> Principal:
        """고객 페이지는 경로의 셀러로 행동한다. 차주 신원 체계가 없으므로 데모 모드에서만 로그인만으로 열고,
        Easy Auth 모드에서는 심사역·관리자의 대리 진입만 허용한다(다른 셀러의 신청·동의·플랜 조작 방지)."""
        if login_on:
            # WAF IP 규칙을 끈 동안에는 데모 비밀번호가 유일한 진입 통제다.
            require_demo_session(request)
        user = deps.demo_principal or parse_principal(request.headers.get(PRINCIPAL_HEADER))
        if user is None:
            raise HTTPException(401, "login required")
        if deps.demo_principal is None and not user.can_decide:
            raise HTTPException(403, "CreditOfficer or CreditManager role required")
        return user

    async def customer_form(request: Request) -> Posted:
        user = customer(request)
        return Posted(user, await checked_form(request, user))

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        return JSONResponse({"status": "ok"})

    def login_page(next_url: str, status_code: int = 200, error: str | None = None) -> HTMLResponse:
        # 화면을 그릴 때마다 새 nonce 쿠키를 심고 폼 토큰을 거기에 묶는다(로그인 CSRF 방지, 이중 제출).
        nonce = secrets.token_urlsafe(16)
        response = render("login.html", None, status_code, page_url="/login?" + urlencode({"next": next_url}),
                          next_url=next_url, login_id=DEMO_LOGIN_ID, error=error,
                          login_csrf=login_csrf_token(csrf_key, nonce))
        response.set_cookie(LOGIN_CSRF_COOKIE, nonce, max_age=LOGIN_CSRF_TTL_S, path="/login", secure=True,
                            httponly=True, samesite="strict")
        return response

    def login_unavailable(next_url: str) -> HTMLResponse:
        return login_page(next_url, 503, error=_("Sign-in is unavailable because the demo password is not set."))

    @app.get("/login", response_class=HTMLResponse)
    def login_form(next: str | None = None) -> HTMLResponse:
        if not login_on:
            raise HTTPException(404)
        if login_closed:
            return login_unavailable(safe_next(next))
        return login_page(safe_next(next))

    @app.post("/login")
    async def login_submit(request: Request):
        if not login_on:
            raise HTTPException(404)
        form = await _form(request)
        target = safe_next(form.get("next"))
        if login_closed:
            return login_unavailable(target)
        if not verify_login_csrf(csrf_key, request.cookies.get(LOGIN_CSRF_COOKIE), form.get("login_csrf")):
            return login_page(target, 403, error=_("The sign-in form expired. Try again."))
        client = client_address(request.headers.get("x-forwarded-for"), request.client.host if request.client else None)
        now = deps.clock().timestamp()
        if login_throttle.blocked(client, now):
            return login_page(target, 429, error=_("Too many sign-in attempts. Try again in a few minutes."))
        password = form.get("password", "")
        password_ok = hmac.compare_digest(password.encode(), deps.demo_password.encode())
        if form.get("username", "").strip() != DEMO_LOGIN_ID or not password_ok:
            login_throttle.fail(client, now)
            return login_page(target, 422, error=_("Incorrect user ID or password."))
        login_throttle.clear(client)
        response = RedirectResponse(target, status_code=303)
        response.set_cookie(DEMO_SESSION_COOKIE, demo_session_token(login_key, int(deps.clock().timestamp())),
                            max_age=DEMO_SESSION_TTL_S, path="/", secure=True, httponly=True, samesite="lax")
        response.delete_cookie(LOGIN_CSRF_COOKIE, path="/login", secure=True, httponly=True, samesite="strict")
        return response

    # 로그아웃도 상태 변경이라 GET 링크(다른 사이트의 이미지·링크로 강제 가능) 대신 CSRF 토큰이 붙은 POST만 받는다.
    @app.post("/logout")
    async def logout(request: Request) -> RedirectResponse:
        if not login_on:
            raise HTTPException(404)
        await checked_form(request, viewer(request))
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(DEMO_SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        return response

    routes = RouteContext(
        deps=deps, render=render, viewer=viewer, decider=decider, customer=customer,
        decider_form=decider_form, customer_form=customer_form, page_texts=page_texts,
        grant_script=grant_script, mt_filter=templates.filters["mt"], csrf_key=csrf_key,
    )
    application_routes.register(app, routes)

    @app.post("/i18n/translate")
    async def machine_translate(request: Request) -> JSONResponse:
        """화면 언어와 원문 언어가 다른 데이터 문구 중 카탈로그에 없는 것을 기계 번역한다(static/mt.js).

        대상 언어는 서버가 정한 화면 언어(i18n.current())다. 본문의 언어 필드는 보지 않고, 티켓은 그 언어로 검증한다.
        실패하면 원문을 그대로 둔다.
        """
        user = viewer(request)
        routes.check_csrf_header(request, user)
        if machine is None:
            return JSONResponse({"error": "disabled"}, status_code=503)
        try:
            body = await json_body(request)
            texts = validate_texts(body)
        except BadBody:
            texts = None
        if texts is None:
            return JSONResponse({"error": "bad_request"}, status_code=400)
        target = i18n.current()
        scope = translate.verified_scope(deps.pseudonym_key, user.user_id, body, texts, target)
        if not scope:
            raise HTTPException(403, "invalid translation grant")
        # 정상 클라이언트는 이미 마스킹한 문구를 보낸다(재마스킹은 변화 없음). 원문이 오면 모델에 가기 전에 가린다.
        mask = Pseudonymizer(deps.pseudonym_key).mask
        texts = [mask(t) for t in texts]
        started = time.monotonic()
        result, out, tokens = "ok", None, (0, 0)
        try:
            out, *tokens = await run_in_threadpool(machine.translate_authorized, texts, target,
                                                   partial(mt_active, scope, check_raw=True))
        except GatewayThrottled:
            result = "throttled"
        except GatewayBlocked:
            result = "blocked"
        except Exception:  # noqa: BLE001 - AgentError·토큰 발급 실패 등. 본문 없이 결과 코드만 남긴다
            result = "failed"
        mt_log.info(
            "machine_translate result=%s items=%d chars=%d latency_ms=%d input_tokens=%d output_tokens=%d",
            result, len(texts), sum(len(t) for t in texts), int((time.monotonic() - started) * 1000), *tokens,
        )
        if out is None:
            return JSONResponse({"error": result}, status_code={"throttled": 429, "blocked": 422}.get(result, 502))
        return JSONResponse({"translations": out})

    loan_routes.register(app, routes)
    borrower_routes.register(app, routes)

    def ops_store() -> OpsStore:
        if deps.ops is None:
            raise HTTPException(404, "ops metrics not configured")
        return deps.ops

    @app.get("/ops", response_class=HTMLResponse)
    def ops_page(request: Request, run: str | None = None) -> HTMLResponse:
        user = viewer(request)
        store = ops_store()
        runs = sorted_runs(store.runs())
        if run is not None and run != RECENT_RUN and run not in runs:
            raise HTTPException(404, "run not found")
        selected = run or default_run(runs) or RECENT_RUN
        docs = scope_docs(store, selected)
        summary = ops_view(docs) if docs else None
        return render("ops.html", user, runs=runs, options=run_options(runs), selected=selected,
                      recent=selected == RECENT_RUN, s=summary,
                      ui=ops_summary(summary, STEP_LABELS) if summary else None,
                      AXIS_LABELS={k: i18n.label(AXIS_LABELS, k) for k in AXIS_LABELS},
                      STEP_LABELS={k: i18n.label(STEP_LABELS, k) for k in STEP_LABELS})

    def system_health() -> SystemHealth:
        if deps.system is None:
            raise HTTPException(404, "system health not configured")
        return deps.system

    def system_page(name: str, user: Principal, health: SystemHealth, hours: int, **ctx: Any) -> HTMLResponse:
        links = health.links
        portal = {"appi": links.resource(links.appi_id) if links.appi_id else None,
                  "workbook": links.resource(links.workbook_id) if links.workbook_id else None}
        return render(name, user, hours=hours, portal=portal, **ctx)

    @app.get("/system", response_class=HTMLResponse)
    def system_frame(request: Request, hours: Hours = 1) -> HTMLResponse:
        user = viewer(request)
        return system_page("system.html", user, system_health(), hours, rules=thresholds())

    @app.get("/system/summary", response_class=HTMLResponse)
    def system_summary(request: Request, hours: Hours = 1) -> HTMLResponse:
        user = viewer(request)
        health = system_health()
        return system_page("_system_summary.html", user, health, hours, s=health.summary(hours))

    @app.get("/system/flow", response_class=HTMLResponse)
    def system_flow(request: Request, hours: Hours = 1) -> HTMLResponse:
        user = viewer(request)
        health = system_health()
        section = health.flow(hours)
        view = flow_view(section.data) if section.ok else None
        return system_page("_system_flow.html", user, health, hours, s=section, view=view)

    @app.get("/system/agents", response_class=HTMLResponse)
    def system_agents(request: Request, hours: Hours = 1) -> HTMLResponse:
        user = viewer(request)
        health = system_health()
        return system_page("_system_agents.html", user, health, hours, s=health.agents(hours))

    @app.get("/system/alerts", response_class=HTMLResponse)
    def system_alerts(request: Request, hours: Hours = 1) -> HTMLResponse:
        user = viewer(request)
        health = system_health()
        return system_page("_system_alerts.html", user, health, hours, s=health.alerts(hours))

    return app
