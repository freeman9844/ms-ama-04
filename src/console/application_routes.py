"""심사역의 신청 목록·접수·상세·결정·채팅."""

import logging
import threading
import time
from functools import partial
from typing import Any
from urllib.parse import quote

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from agents.officer_chat import MANUAL_TOPICS, answer_topic
from agents.pretranslate import translation_scope
from agents.runtime import AgentError, GatewayBlocked, GatewayThrottled
from console import i18n
from console.assessment import assessment_panels
from console.auth import Principal
from console.customer import APPLY_ERRORS, validate_request
from console.dashboard import detail_summary, home_summary
from console.i18n import _
from console.officer_chat import (
    CHAT_ERRORS, CHAT_TOPICS, answer_markup, build_snapshot, chat_topics, clean_history, validate_question,
)
from console.opinion import opinion_panel, review_history
from console.route_context import (
    DECISION_ERRORS, DEMO_APPLICANTS, STATUS_LIMIT, WATCH_LIMIT, BadBody, Posted, RouteContext, json_body, read_raw,
    retry_url, state_tag, usd_or_404, watch_url,
)
from console.statuses import TERMINAL
from console.translate import page_scope
from console.views import DECIDABLE, case_masker, detail_view, load_raw
from journey.models import OfficerMessage
from journey.validation import validate_officer_decision
from shared.money import parse_usd_cents
from shared.product_context import has_foreign_money, is_usd, require_product

DECISION_QUEUE = "officer-decisions"
chat_log = logging.getLogger("console.chat")
# 홈 신청 목록 건수(테스트 신청 제외). 홈 통계는 건수 제한 없이 모든 신청을 집계한다.
HOME_LIST_LIMIT = 20
# 접수한 심사역 결정 표시의 최대 유지 시간. 큐 처리가 멈춰도 이 시간이 지나면 다시 결정할 수 있다.
DECISION_MARK_SECONDS = 300


def _chat_error(code: str, usd: bool = False) -> JSONResponse:
    status, message = CHAT_ERRORS[code]
    return JSONResponse({"error": message if usd else i18n.gettext(message)}, status_code=status)


def register(app: FastAPI, ctx: RouteContext) -> None:
    deps, render = ctx.deps, ctx.render

    # 접수한 심사역 결정 표시(application_id → (보낼 때 문서 지문, 만료 시각)). 오케스트레이터는 먼저 온 결정만
    # 반영하므로, 같은 문서 상태에 온 두 번째 결정은 202로 받아 조용히 버려지지 않게 여기서 409로 돌려보낸다.
    # 문서가 바뀌면(반영·거부 기록) 지문이 달라져 표시는 저절로 풀린다. 프로세스 메모리라 레플리카 하나(maxReplicas 1)를 전제한다.
    decision_marks: dict[str, tuple[str, float]] = {}
    decision_lock = threading.Lock()

    def decision_pending(application_id: str, state: str) -> bool:
        with decision_lock:
            mark = decision_marks.get(application_id)
            return mark is not None and mark[0] == state and mark[1] > time.monotonic()

    def reserve_decision(application_id: str, state: str) -> bool:
        now = time.monotonic()
        with decision_lock:
            for key in [k for k, (_tag, expires) in decision_marks.items() if expires <= now]:
                del decision_marks[key]
            mark = decision_marks.get(application_id)
            if mark is not None and mark[0] == state:
                return False
            decision_marks[application_id] = (state, now + DECISION_MARK_SECONDS)
            return True

    def release_decision(application_id: str, state: str) -> None:
        with decision_lock:
            if (decision_marks.get(application_id) or ("",))[0] == state:
                del decision_marks[application_id]

    def detail(user: Principal, doc: dict[str, Any], status_code: int = 200, **extra: Any) -> HTMLResponse:
        state = state_tag(doc)
        extra.setdefault("decision_pending", decision_pending(doc["application_id"], state))
        raw, _ = read_raw(lambda: load_raw(deps.raw, doc), doc["application_id"])
        view = detail_view(doc, raw, deps.pseudonym_key, restore=user.can_restore)
        in_progress = doc.get("status") not in DECIDABLE | TERMINAL
        consents = deps.privacy.consents_for_application(doc["application_id"]) if deps.privacy else None
        texts = ctx.page_texts(raw, doc["application_id"], translation_scope("applications", doc))
        return render("detail.html", user, status_code, texts=texts,
                      page_url=f"/applications/{quote(doc['application_id'], safe='')}",
                      v=view, ui=detail_summary(view), panels=assessment_panels(view),
                      op=opinion_panel(view), history=review_history(doc, published=bool(view["assessment"])),
                      in_progress=in_progress, state=state,
                      consents=consents, chat_enabled=deps.chat is not None,
                      chat_topics=chat_topics(view) if deps.chat is not None and view.get("policy") else [],
                      **extra)

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request) -> HTMLResponse:
        user = ctx.viewer(request)
        rows = deps.store.list_recent(HOME_LIST_LIMIT)
        status_rows = deps.store.list_status_rows()
        ui = home_summary(status_rows)
        return render("list.html", user, rows=rows, ui=ui, limit=HOME_LIST_LIMIT,
                      status_capped=len(status_rows) >= STATUS_LIMIT, status_limit=STATUS_LIMIT)

    @app.get("/applications/rows", response_class=HTMLResponse)
    def rows(request: Request) -> HTMLResponse:
        return render("_rows.html", ctx.viewer(request), rows=deps.store.list_recent(HOME_LIST_LIMIT))

    @app.get("/applications/new", response_class=HTMLResponse)
    def new_form(request: Request) -> HTMLResponse:
        return render("new.html", ctx.decider(request))

    @app.post("/applications")
    def submit(posted: Posted = Depends(ctx.decider_form)):
        user, form = posted.user, posted.form
        if code := validate_request(form, DEMO_APPLICANTS):
            return render("new.html", user, 422, page_url="/applications/new", error=_(APPLY_ERRORS[code]), form=form)
        if not deps.usd_origination_enabled:
            return render("new.html", user, 503, page_url="/applications/new",
                          error=_("New USD applications are not open yet."), form=form)
        req = ctx.start(form, "console")
        return RedirectResponse(f"/applications/{quote(req.application_id, safe='')}", status_code=303)

    @app.get("/applications/{application_id}", response_class=HTMLResponse)
    def show(application_id: str, request: Request) -> HTMLResponse:
        user = ctx.viewer(request)
        doc = deps.store.get(application_id)
        path = f"/applications/{quote(application_id, safe='')}"
        if doc is None:
            return render("pending.html", user, 404, application_id=application_id,
                          retry_url=retry_url(request, path, WATCH_LIMIT))
        usd_or_404(doc, "application")
        return detail(user, doc, watch_url=watch_url(request, path, state_tag(doc)))

    @app.post("/applications/{application_id}/decision", response_class=HTMLResponse)
    def decide(application_id: str, posted: Posted = Depends(ctx.decider_form)) -> HTMLResponse:
        user, form = posted.user, posted.form
        doc = usd_or_404(deps.store.get(application_id), "application")
        if doc.get("status") not in DECIDABLE:
            raise HTTPException(409, "application is not awaiting an officer decision")
        product = require_product(doc)
        state = state_tag(doc)
        if form.get("state") != state:
            return detail(user, doc, 409, error=_("The application has changed. Review the changes and decide again."),
                          form=form)
        taken = _("Another decision has already been submitted. Please wait until it is applied.")
        if decision_pending(application_id, state):
            return detail(user, doc, 409, error=taken)
        kind = form.get("decision", "")
        amount_text = form.get("amount_usd", "").strip()
        try:
            amount = None if kind == "decline" or not amount_text else parse_usd_cents(amount_text)
        except ValueError:
            amount = None
        # 심사역 ID는 폼이 아니라 로그인 주체에서만 가져온다.
        raw_decision = {
            "decision": kind,
            "officer_id": user.user_id,
            **product.model_dump(),
            "amount_cents": amount,
            "reason": form.get("reason", "").strip(),
            "policy_override": form.get("policy_override", "") == "1",
        }
        unexpected = {*product.model_dump(), "amount_cents"}
        if unexpected.intersection(form) or has_foreign_money(form) or (amount is None and amount_text and kind != "decline"):
            decision, error = None, "invalid_payload"
        else:
            decision, error = validate_officer_decision(raw_decision, doc.get("policy"), doc.get("requested_amount_cents"))
        if error:
            return detail(user, doc, 422, error=_(DECISION_ERRORS.get(error, error)), error_code=error, form=form)
        if not reserve_decision(application_id, state):
            return detail(user, doc, 409, error=taken)
        message = OfficerMessage(application_id=application_id, decision=decision.model_dump(mode="json"))
        try:
            deps.queue.send(DECISION_QUEUE, message.model_dump(mode="json"))
        except Exception:
            release_decision(application_id, state)
            raise
        return render("sent.html", user, 202, page_url=f"/applications/{quote(application_id, safe='')}",
                      application_id=application_id, decision=decision, since=state)

    @app.post("/applications/{application_id}/chat")
    async def officer_chat(application_id: str, request: Request) -> JSONResponse:
        user = ctx.viewer(request)
        ctx.check_csrf_header(request, user)
        try:
            body = await json_body(request)
        except BadBody:
            return _chat_error("bad_request")
        doc = await run_in_threadpool(deps.store.get, application_id)
        usd = is_usd(doc)
        if deps.chat is None:
            return _chat_error("disabled", usd)
        if doc is None or not usd:
            return _chat_error("not_found")
        topic = body.get("topic")
        if topic is not None and (not isinstance(topic, str) or topic not in CHAT_TOPICS):
            return _chat_error("bad_request", usd)
        question = None
        if topic is None:
            question = validate_question(body.get("question"))
            if question is None:
                return _chat_error("invalid_question", usd)
        # 스냅샷은 원천 없이(raw=None) 저장된 가명 텍스트로만 만든다. 원천은 심사역이 쓴 질문·대화를 그 건의
        # 가명처리기로 가리는 데만 쓴다. 원천을 읽다 오류가 나면 엔티티 없이 가린 문장을 보내지 않고 실패로 답한다.
        raw, readable = await run_in_threadpool(read_raw, lambda: load_raw(deps.raw, doc), application_id)
        if not readable or raw is None:
            return _chat_error("failed", usd)
        masker = case_masker(raw, deps.pseudonym_key)
        try:
            snapshot = build_snapshot(detail_view(doc, None, deps.pseudonym_key, restore=False))
        except ValueError:
            return _chat_error("failed", usd)

        async def chat_reply(text: str) -> JSONResponse:
            # 답(answer)과 대화 기록은 영어 그대로 둔다. html은 화면 언어로 그린다: 라벨은 카탈로그, 인용 근거 문구는 |mt 경로.
            # html을 그리다 실패하면 이미 만든 답을 버리지 않고 html 없이 보낸다(화면은 textContent로 보인다).
            try:
                page = await run_in_threadpool(ctx.page_texts, raw, application_id, translation_scope("applications", doc))
                with page_scope(page):
                    html = str(answer_markup(text, ctx.mt_filter)) + ctx.grant_script(page, user)
            except Exception as e:  # noqa: BLE001
                chat_log.warning("officer_chat application_id=%s markup=failed error=%s", application_id, type(e).__name__)
                return JSONResponse({"answer": text})
            return JSONResponse({"answer": text, "html": html})

        if topic is not None:
            manual = (await run_in_threadpool(deps.chat.topic_manual, snapshot)
                      if topic in MANUAL_TOPICS else ())
            chat_log.info("officer_chat application_id=%s result=ok topic=%s latency_ms=0 input_tokens=0 output_tokens=0",
                          application_id, topic)
            return await chat_reply(answer_topic(snapshot, topic, "en", manual))
        started = time.monotonic()
        result, answer = "ok", None
        failed_usage = (0, 0)
        try:
            answer = await run_in_threadpool(partial(deps.chat.ask, mask=masker.mask_free_text), snapshot,
                                             clean_history(body.get("history")), question, "en")
            if answer.verification_failed:
                result = "verification_failed"
        except AgentError as error:
            result = ("throttled" if isinstance(error, GatewayThrottled)
                      else "blocked" if isinstance(error, GatewayBlocked) else "failed")
            failed_usage = (error.input_tokens, error.output_tokens)
        except Exception:  # noqa: BLE001 - 토큰 발급 실패 등. 본문 없이 결과 코드만 남긴다
            result = "failed"
        chat_log.info(
            "officer_chat application_id=%s result=%s latency_ms=%d input_tokens=%d output_tokens=%d issues=%s",
            application_id, result, int((time.monotonic() - started) * 1000),
            answer.input_tokens if answer else failed_usage[0], answer.output_tokens if answer else failed_usage[1],
            ",".join(answer.issue_codes) if answer else "",
        )
        if answer is None:
            return _chat_error(result, usd)
        return await chat_reply(answer.answer)
