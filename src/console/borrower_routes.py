"""고객 신청과 차주 화면, 동의·이의제기 및 상환 플랜 처리."""

from typing import Any
from urllib.parse import quote, urlencode

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError

from agents.pretranslate import translation_scope
from console import i18n
from console.auth import Principal
from console.customer import APPLY_ERRORS, CONSENT_ITEMS, customer_status, validate_apply
from console.i18n import _
from console.monitoring import PLAN_OPTION_LABELS, borrower_plan
from console.privacy import DEMO_ACTIONS, PrivacyStore
from console.route_context import (
    DECISION_ERRORS, DEMO_APPLICANTS, LIST_LIMIT, RESTRUCTURE_QUEUE, SCENE_APPLICANTS, Posted, RouteContext,
    read_raw, retry_url, usd_or_404,
)
from console.views import case_masker, decision_for_display, entered_text_for_display, load_raw
from journey.models import (
    CONSENT_PURPOSE, CONSENT_TTL_DAYS, AutoAdjustWithdraw, ConsentCommand, PlanChoice, UsdGrievanceDecision,
    UsdGrievanceSubmission,
)
from journey.validation import usd_rereview_error
from shared.auto_adjust import AUTO_ADJUST_TERMS_VERSION, auto_adjust_state
from shared.contracts import USD_V1
from shared.money import parse_usd_cents
from shared.portfolio import in_portfolio
from shared.product_context import has_foreign_money, is_usd, require_product
from shared.sellers import USD_SELLERS

CONSENT_COMMAND_QUEUE = "consent-commands"
GRIEVANCE_QUEUE = "grievances"
GRIEVANCE_DECISION_QUEUE = "grievance-decisions"
# 고객 신청 현황(/apply/{id})이 문서 생성을 기다리는 최대 새로 고침 횟수(3초 × 40 = 2분).
APPLY_WAIT_LIMIT = 40
# 고객 콘솔 '내 대출 관리' 메뉴(경로 끝 이름 → 템플릿). status는 /borrower/{id} 자체다.
BORROWER_PAGES = {
    "status": "borrower.html", "plans": "borrower_plans.html", "notices": "borrower_notices.html",
    "consents": "borrower_consents.html", "grievances": "borrower_grievances.html",
}


def register(app: FastAPI, ctx: RouteContext) -> None:
    deps, render = ctx.deps, ctx.render

    def apply_form(user: Principal, status_code: int = 200, **extra: Any) -> HTMLResponse:
        return render("apply.html", user, status_code, consent_items=CONSENT_ITEMS, purpose=CONSENT_PURPOSE,
                      page_url="/apply?" + urlencode({"applicant_id": extra.get("applicant_id") or ""}),
                      ttl_days=CONSENT_TTL_DAYS, auto_adjust_terms=AUTO_ADJUST_TERMS_VERSION, **extra)

    @app.get("/apply", response_class=HTMLResponse)
    def apply_page(request: Request, applicant_id: str | None = None):
        user = ctx.customer(request)
        if applicant_id not in DEMO_APPLICANTS:
            return RedirectResponse("/borrower", status_code=303)
        return apply_form(user, applicant_id=applicant_id)

    @app.post("/apply")
    def apply_submit(posted: Posted = Depends(ctx.customer_form)):
        user, form = posted.user, posted.form
        chosen = form.get("applicant_id", "").strip()
        if chosen not in DEMO_APPLICANTS:
            return RedirectResponse("/borrower", status_code=303)
        code = validate_apply(form, DEMO_APPLICANTS)
        if code:
            return apply_form(user, 422, error=_(APPLY_ERRORS[code]), error_code=code, form=form,
                              applicant_id=chosen)
        if not deps.usd_origination_enabled:
            return apply_form(user, 503, error=_("New USD applications are not open yet."), applicant_id=chosen, form=form)
        req = ctx.start(form, "customer")
        return RedirectResponse(f"/apply/{quote(req.application_id, safe='')}?applicant_id={quote(req.applicant_id, safe='')}",
                                status_code=303)

    @app.get("/apply/{application_id}", response_class=HTMLResponse)
    def apply_status(application_id: str, request: Request, applicant_id: str | None = None) -> HTMLResponse:
        user = ctx.customer(request)
        doc = deps.store.get(application_id)
        if doc is not None and doc.get("source") != "customer":
            raise HTTPException(404, "not a customer application")
        if doc is not None:
            usd_or_404(doc, "application")
        # 문서가 생기기 전(접수 직후 대기)에는 신청할 때 고른 사업자로 메뉴를 유지한다.
        chosen = doc.get("applicant_id") if doc else (applicant_id if applicant_id in DEMO_APPLICANTS else None)
        wait_url = None if doc else retry_url(request, f"/apply/{quote(application_id, safe='')}", APPLY_WAIT_LIMIT)
        if wait_url and chosen:
            wait_url += f"&applicant_id={quote(chosen, safe='')}"
        return render("apply_status.html", user, application_id=application_id, s=customer_status(doc),
                      seller=(USD_SELLERS[chosen].business_name if chosen in USD_SELLERS else chosen),
                      waiting=doc is None,
                      wait_url=wait_url, applicant_id=chosen,
                      requested=doc.get("requested_amount_cents") if doc else None,
                      tenor=doc.get("requested_tenor_months") if doc else None)

    # ── 동의 수명주기·이의제기(P5b) ──

    def privacy() -> PrivacyStore:
        if deps.privacy is None:
            raise HTTPException(404, "privacy views not configured")
        return deps.privacy

    def sent(user: Principal, message: str, back_url: str, back_label: str, **extra: Any) -> HTMLResponse:
        return render("privacy_sent.html", user, 202, page_url=back_url, message=message, back_url=back_url,
                      back_label=back_label, **extra)

    def customer_sent(user: Principal, applicant_id: str, page: str, message: str) -> HTMLResponse:
        back = {"plans": _("Back to repayment plan"), "consents": _("Back to consents"), "grievances": _("Back to grievance")}[page]
        return sent(user, message, borrower_url(applicant_id, page), back,
                    layout="customer_base.html", applicant_id=applicant_id, nav=page)

    def borrower_url(applicant_id: str, page: str = "status") -> str:
        base = f"/borrower/{quote(applicant_id, safe='')}"
        return base if page == "status" else f"{base}/{page}"

    def newest_first(applications: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return sorted(applications, key=lambda d: str(d.get("submitted_at") or ""), reverse=True)

    def borrower_page(user: Principal, applicant_id: str, page: str = "status", status_code: int = 200,
                      **extra: Any) -> HTMLResponse:
        store = privacy()
        consents = store.consents_for_applicant(applicant_id)
        applications = newest_first(deps.store.for_applicant(applicant_id))
        loans = borrower_loans(applicant_id, applications) if page in {"plans", "notices"} else []
        grievances = store.grievances_for_applicant(applicant_id)
        rows = [
            {"application_id": doc["application_id"], "received_on": str(doc.get("submitted_at") or "")[:10],
             "amount": doc.get("requested_amount_cents"), "tenor": doc.get("requested_tenor_months"),
             "s": customer_status(doc),
             "link": doc.get("source") == "customer"}
            for doc in applications
        ]
        # 동의 관리: 최신 신청의 동의(심사 + 사후 감시, 대출 id = 신청 id)가 현재, 나머지는 이전 기록이다.
        latest_id = rows[0]["application_id"] if rows else None
        current = [c for c in consents if latest_id is None or c.get("application_id") == latest_id]
        past = [c for c in consents if c not in current]
        return render(
            BORROWER_PAGES[page], user, status_code, page_url=borrower_url(applicant_id, page),
            applicant_id=applicant_id, consents=current, past_consents=past, rows=rows,
            applications=applications, grievances=grievances,
            plans=borrower_plans(loans) if page in {"plans", "notices"} else [], **extra,
        )

    def borrower_loans(applicant_id: str, applications: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """최신 대출(대출 id = 신청 id) 하나. 최신 신청이 대출 전이면 직전 대출. 없거나 모니터링이 없으면 빈 목록."""
        if deps.monitoring is None:
            return []
        for doc in newest_first(applications):
            loan = deps.monitoring.get_loan(doc["application_id"])
            if loan is not None and loan.get("applicant_id") == applicant_id and is_usd(doc) and is_usd(loan):
                return [loan]
        return []

    def borrower_plans(loans: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """대출별 셀프 플랜 제안과 받은 안내."""
        plans = []
        for loan in loans:
            replay_id = (loan.get("monitoring") or {}).get("replay_id")
            contacts = deps.monitoring.get_contacts(loan["id"], replay_id) if replay_id else None
            plans.append(borrower_plan(loan, contacts))
        return plans

    @app.get("/borrower", response_class=HTMLResponse)
    def borrower_index(request: Request) -> HTMLResponse:
        user = ctx.customer(request)
        privacy()
        return render("customer_select.html", user, applicants=SCENE_APPLICANTS)

    @app.get("/borrower/{applicant_id}", response_class=HTMLResponse)
    def borrower(applicant_id: str, request: Request) -> HTMLResponse:
        return borrower_page(ctx.customer(request), applicant_id)

    @app.get("/borrower/{applicant_id}/{page}", response_class=HTMLResponse)
    def borrower_menu(applicant_id: str, page: str, request: Request) -> HTMLResponse:
        user = ctx.customer(request)
        if page not in BORROWER_PAGES or page == "status":
            raise HTTPException(404, "unknown page")
        return borrower_page(user, applicant_id, page)

    @app.get("/borrower/{applicant_id}/consents/{consent_id}/proof", response_class=HTMLResponse)
    def borrower_proof(applicant_id: str, consent_id: str, request: Request) -> HTMLResponse:
        user = ctx.customer(request)
        store = privacy()
        consent = store.get_consent(consent_id)
        doc = store.get_proof(consent_id) if consent and consent.get("applicant_id") == applicant_id else None
        if doc is None:
            raise HTTPException(404, "deletion proof not found")
        return render("proof.html", user, p=doc, layout="customer_base.html", applicant_id=applicant_id,
                      nav="consents", back_url=borrower_url(applicant_id, "consents"), back_label=_("Back to consents"))

    @app.post("/borrower/{applicant_id}/consents/{consent_id}/revoke", response_class=HTMLResponse)
    def borrower_revoke(applicant_id: str, consent_id: str, posted: Posted = Depends(ctx.customer_form)) -> HTMLResponse:
        user = posted.user
        doc = privacy().get_consent(consent_id)
        if doc is None or doc.get("applicant_id") != applicant_id:
            raise HTTPException(404, "consent not found")
        if doc.get("status") != "granted":
            raise HTTPException(409, "consent is not active")
        command = ConsentCommand(
            consent_id=consent_id, action="revoke", requested_by=f"borrower:{applicant_id}"[:64],
            application_id=doc.get("application_id"),
        )
        # 목적 종료 전용 필드(purpose·delete_at)는 비어 있으면 싣지 않는다(이전 버전 오케스트레이터가 extra를 거부한다).
        ctx.queue_servicing(CONSENT_COMMAND_QUEUE, doc, command, exclude_none=True)
        return customer_sent(user, applicant_id, "consents", _(
            "Requested revocation of consent %(id)s. A deletion proof appears once the source data is deleted.", id=consent_id))

    @app.post("/borrower/{applicant_id}/grievances", response_class=HTMLResponse)
    def borrower_grievance(applicant_id: str, posted: Posted = Depends(ctx.customer_form)) -> HTMLResponse:
        user, form = posted.user, posted.form
        privacy()
        application_id = form.get("application_id", "")
        doc = deps.store.get(application_id)
        if doc is None or doc.get("applicant_id") != applicant_id or not in_portfolio(doc):
            raise HTTPException(404, "application not found")
        if not doc.get("officer_decision"):
            raise HTTPException(409, "application has no decision yet")
        try:
            message = UsdGrievanceSubmission(
                **USD_V1.model_dump(),
                grievance_id=deps.new_grievance_id(), application_id=application_id, applicant_id=applicant_id,
                text=form.get("text", ""),
            )
        except ValidationError:
            return borrower_page(user, applicant_id, "grievances", 422,
                                 error=_("Grievance details must be 1 to 1,000 characters."), form=form)
        deps.queue.send(GRIEVANCE_QUEUE, message.model_dump(mode="json"))
        return customer_sent(user, applicant_id, "grievances", _(
            "Grievance %(id)s received. A reply appears once an officer handles it.", id=message.grievance_id))

    @app.post("/borrower/{applicant_id}/plan", response_class=HTMLResponse)
    def borrower_plan_choice(applicant_id: str, posted: Posted = Depends(ctx.customer_form)) -> HTMLResponse:
        """셀프 상환 플랜 선택. 만료(고객 응답 없이 계속)·응답이 끝난 제안에는 고를 수 없다(409)."""
        user, form = posted.user, posted.form
        loan = ctx.monitoring_store().get_loan(form.get("loan_id", ""))
        if loan is None or loan.get("applicant_id") != applicant_id:
            raise HTTPException(404, "loan not found")
        offer = (loan.get("repayment") or {}).get("offer")
        if not offer or offer.get("status") != "open" or offer.get("offer_id") != form.get("offer_id"):
            return borrower_page(user, applicant_id, "plans", 409, error=_("This repayment plan offer is already closed."))
        option = form.get("option", "")
        if option not in {o.get("option") for o in offer.get("options") or ()}:
            return borrower_page(user, applicant_id, "plans", 422, error=_("That plan is not part of the offer."))
        try:
            message = PlanChoice(kind="plan_choice", loan_id=loan["id"], offer_id=offer["offer_id"], option=option)
        except ValidationError:
            return borrower_page(user, applicant_id, "plans", 422, error=_("That plan is not part of the offer."))
        ctx.queue_servicing(RESTRUCTURE_QUEUE, loan, message)
        label = i18n.label(PLAN_OPTION_LABELS, message.option)
        text = (_("Plan (%(label)s) selected. Repayment continues on the current schedule.", label=label) if message.option == "keep"
                else _("Plan (%(label)s) selected. The result appears in the Repayment plan menu once an officer confirms.", label=label))
        return customer_sent(user, applicant_id, "plans", text)

    @app.post("/borrower/{applicant_id}/auto-adjust/withdraw", response_class=HTMLResponse)
    def borrower_auto_adjust_withdraw(applicant_id: str, posted: Posted = Depends(ctx.customer_form)) -> HTMLResponse:
        """상환 일정 자동 조정 끄기. 켜진 동의만 끌 수 있고(409) 다시 켜기는 없다."""
        user, form = posted.user, posted.form
        loan = ctx.monitoring_store().get_loan(form.get("loan_id", ""))
        if loan is None or loan.get("applicant_id") != applicant_id:
            raise HTTPException(404, "loan not found")
        if auto_adjust_state(loan) != "on":
            return borrower_page(user, applicant_id, "plans", 409, error=_("Automatic schedule adjustment is not on for this loan."))
        message = AutoAdjustWithdraw(kind="auto_adjust_withdraw", loan_id=loan["id"],
                                     requested_by=f"borrower:{applicant_id}"[:64])
        ctx.queue_servicing(RESTRUCTURE_QUEUE, loan, message)
        return customer_sent(user, applicant_id, "plans", _(
            "Requested to turn off automatic schedule adjustment for loan %(id)s. It applies from the next step.", id=loan["id"]))

    @app.post("/applications/{application_id}/consents/{consent_id}/{action}", response_class=HTMLResponse)
    def consent_demo(application_id: str, consent_id: str, action: str, posted: Posted = Depends(ctx.decider_form)) -> HTMLResponse:
        user = posted.user
        if action not in DEMO_ACTIONS:
            raise HTTPException(404, "unknown action")
        doc = privacy().get_consent(consent_id)
        if doc is None or doc.get("application_id") != application_id:
            raise HTTPException(404, "consent not found")
        if doc.get("status") != "granted":
            raise HTTPException(409, "consent is not active")
        # 요청자는 폼이 아니라 로그인 주체에서만 가져온다.
        command = ConsentCommand(
            consent_id=consent_id, action=action, requested_by=user.user_id, application_id=application_id
        )
        ctx.queue_servicing(CONSENT_COMMAND_QUEUE, doc, command, exclude_none=True)
        return sent(user, _("Sent the '%(action)s' command to consent %(id)s.", id=consent_id, action=i18n.label(DEMO_ACTIONS, action)),
                    f"/applications/{quote(application_id, safe='')}", _("Back to application details"))

    @app.get("/consents/{consent_id}/proof", response_class=HTMLResponse)
    def proof(consent_id: str, request: Request) -> HTMLResponse:
        user = ctx.viewer(request)
        doc = privacy().get_proof(consent_id)
        if doc is None:
            raise HTTPException(404, "deletion proof not found")
        return render("proof.html", user, p=doc)

    @app.get("/grievances", response_class=HTMLResponse)
    def grievances(request: Request) -> HTMLResponse:
        user = ctx.viewer(request)
        return render("grievances.html", user, rows=privacy().list_grievances(LIST_LIMIT))

    def grievance_or_404(application_id: str, grievance_id: str) -> dict[str, Any]:
        return usd_or_404(privacy().get_grievance(application_id, grievance_id), "grievance")

    def grievance_page(user: Principal, doc: dict[str, Any], status_code: int = 200, **extra: Any) -> HTMLResponse:
        owner = doc["application_id"]
        record = doc.get("record") or {}
        decision = record.get("officer_decision")
        application, _ = read_raw(lambda: deps.store.get(owner), owner)
        raw = read_raw(lambda: load_raw(deps.raw, application), owner)[0] if application else None
        texts = ctx.page_texts(raw, owner, translation_scope("applications", application or {}))
        if not user.can_restore:
            # 이의 내용·결정 사유·조건·회신은 입력된 그대로 저장된다. 감사자에게는 이 건의 가명처리기로 가려 보여 준다.
            mask = case_masker(raw, deps.pseudonym_key).mask if raw else None
            doc = entered_text_for_display(doc, ("text",), mask)
            if decision:
                doc["record"] = {**record, "officer_decision": decision_for_display(decision, mask)}
            if doc.get("decision"):
                doc["decision"] = decision_for_display(doc["decision"], mask)
            doc["reply"] = entered_text_for_display(doc.get("reply"), ("title", "body"), mask)
        return render("grievance.html", user, status_code, texts=texts, g=doc,
                      page_url=f"/grievances/{quote(owner, safe='')}/{quote(str(doc.get('grievance_id') or ''), safe='')}", **extra)

    @app.get("/grievances/{application_id}/{grievance_id}", response_class=HTMLResponse)
    def grievance(application_id: str, grievance_id: str, request: Request) -> HTMLResponse:
        user = ctx.viewer(request)
        doc = grievance_or_404(application_id, grievance_id)
        return grievance_page(user, doc)

    @app.post("/grievances/{application_id}/{grievance_id}/decision", response_class=HTMLResponse)
    def grievance_decision(application_id: str, grievance_id: str, posted: Posted = Depends(ctx.decider_form)) -> HTMLResponse:
        user, form = posted.user, posted.form
        doc = grievance_or_404(application_id, grievance_id)
        if doc.get("status") != "pending_officer":
            raise HTTPException(409, "grievance is not pending")
        outcome = form.get("outcome", "")
        rereview = outcome == "rereview"
        new_decision = form.get("new_decision", "") if rereview else ""
        product = require_product(doc)

        def invalid(message: str, code: str | None = None) -> HTMLResponse:
            return grievance_page(user, doc, 422, error=message, error_code=code, form=form)

        record = doc.get("record") or {}
        if not is_usd(record):
            return invalid(_("Grievance record product mismatch."))
        if has_foreign_money(form) or "amount_cents" in form:
            return invalid(_("Enter the amount in USD."))
        amount_text = form.get("amount_usd", "").strip()
        try:
            amount = parse_usd_cents(amount_text) if amount_text else None
        except ValueError:
            return invalid(_("Enter a dollar amount with at most two decimal places."))
        if amount_text and amount is None:
            return invalid(_(DECISION_ERRORS["invalid_payload"]))
        try:
            # 심사역 ID는 폼이 아니라 로그인 주체에서만 가져온다.
            message = UsdGrievanceDecision(
                grievance_id=grievance_id, application_id=application_id, outcome=outcome,
                officer_id=user.user_id, reason=form.get("reason", ""), new_decision=new_decision or None,
                **product.model_dump(), amount_cents=amount,
            )
        except ValidationError:
            return invalid(_("Check the outcome and reason (a re-review needs a new decision)."))
        if rereview:
            if error := usd_rereview_error(message, record.get("policy") or {}):
                return invalid(_(DECISION_ERRORS.get(error, error)), error)
        deps.queue.send(GRIEVANCE_DECISION_QUEUE, message.model_dump(mode="json"))
        return sent(user, _("Sent the resolution (%(outcome)s) for grievance %(id)s. A reply draft will be recorded shortly.", id=grievance_id, outcome=outcome),
                    f"/grievances/{quote(application_id, safe='')}/{quote(grievance_id, safe='')}", _("Back to grievance"))
