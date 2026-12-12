"""대출 사후 관리·재생·조정과 추심 제안 처리."""

import re
from typing import Any
from urllib.parse import quote, urlencode

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import ValidationError

from agents.collections import RepaymentCase, proposal_text_issues
from agents.monitoring import WEEKS
from agents.pretranslate import translation_scope
from agents.repayment import current_quoted_installment
from console.auth import Principal
from console.dashboard import loan_summary, loans_summary
from console.i18n import _
from console.monitoring import load_monitoring_raw, loan_view
from console.route_context import (
    LIST_LIMIT, RESTRUCTURE_QUEUE, Posted, RouteContext, read_raw, state_tag, usd_or_404, watch_url,
)
from journey.models import (
    CollectionsDecision, OfferExpire, PlanDecision, ReplayRequest, RestructureDecision, replay_held, replay_in_progress,
)

REPLAY_QUEUE = "monitoring-replay"

_TOO_LONG = re.compile(r"문구가 (\d+)자를 넘습니다\((\d+)자\)\.")
_BANNED = re.compile(r"금지 표현 '(.+)'이\(가\) 들어 있습니다\.")


# 값이 없는 사유는 영어 원문 메시지 키로 바꿔 번역한다.
_ISSUES = {"문구가 비어 있습니다.": "The message is empty.", "가명 토큰이 들어 있습니다.": "The message contains a pseudonym token."}


def _issue_text(issue: str) -> str:
    """agents.collections.message_issues의 한국어 사유를 화면 언어로. 금지 표현 자체는 고객 문구라 그대로 둔다."""
    if m := _TOO_LONG.fullmatch(issue):
        return _("The message exceeds %(max)s characters (%(n)s).", max=m.group(1), n=m.group(2))
    if m := _BANNED.fullmatch(issue):
        return _("Contains the banned phrase '%(phrase)s'.", phrase=m.group(1))
    return _(_ISSUES.get(issue, issue))


def _payoff_pending(loan: dict[str, Any]) -> bool:
    mon = loan.get("monitoring") or {}
    return mon.get("status") == "completed" and bool(mon.get("payoff_pending"))


def register(app: FastAPI, ctx: RouteContext) -> None:
    deps, render = ctx.deps, ctx.render

    def loan_or_404(loan_id: str) -> dict[str, Any]:
        return usd_or_404(ctx.monitoring_store().get_loan(loan_id), "loan")

    def loan_alerts(loan: dict[str, Any]) -> list[dict[str, Any]]:
        replay_id = (loan.get("monitoring") or {}).get("replay_id")
        return ctx.monitoring_store().list_alerts(loan["id"], replay_id) if replay_id else []

    def loan_sent(user: Principal, loan: dict[str, Any], message: str, note: str | None = None,
                  alerts: list[dict[str, Any]] | None = None) -> HTMLResponse:
        """alerts는 라우트가 이미 읽었으면 넘겨 받아 경보 조회를 한 번만 한다."""
        return render("loan_sent.html", user, 202, page_url=f"/loans/{quote(loan['id'], safe='')}",
                      loan_id=loan["id"], message=message, note=note,
                      since=state_tag(loan, loan_alerts(loan) if alerts is None else alerts))

    def loan_page(user: Principal, loan: dict[str, Any], status_code: int = 200,
                  request: Request | None = None, alerts: list[dict[str, Any]] | None = None,
                  **extra: Any) -> HTMLResponse:
        mon = loan.get("monitoring") or {}
        alerts = loan_alerts(loan) if alerts is None else alerts
        path = f"/loans/{quote(loan['id'], safe='')}"
        # 접힌 원장의 열림 상태는 ?ledger=open으로 들고 다녀 새로 고침에도 남게 한다.
        query = [(k, val) for k, val in (request.query_params.multi_items() if request else ()) if k != "ledger"]
        ledger_open = request is not None and request.query_params.get("ledger") == "open"
        if request is not None:
            url = watch_url(request, path, state_tag(loan, alerts))
            extra["watch_url"] = f"{url}&ledger=open" if url and ledger_open else url
        toggle = query if ledger_open else [*query, ("ledger", "open")]
        extra.update(ledger_open=ledger_open, ledger_toggle_url=f"{path}?{urlencode(toggle)}" if toggle else path)
        raw = read_raw(lambda: load_monitoring_raw(deps.raw, loan), loan["id"])[0]
        contacts = ctx.monitoring_store().get_contacts(loan["id"], mon["replay_id"]) if mon.get("replay_id") else None
        view = loan_view(loan, alerts, raw, deps.pseudonym_key, restore=user.can_restore, contacts=contacts)
        blocked = replay_in_progress(mon, deps.clock())
        return render("loan.html", user, status_code, page_url=path, texts=ctx.page_texts(raw, loan["id"], translation_scope("loans", loan)), v=view, ui=loan_summary(view),
                      replay_blocked=blocked, payoff_pending=_payoff_pending(loan),
                      replay_held=replay_held(mon), weeks_left=WEEKS - (mon.get("paused_week") or 0), **extra)

    @app.get("/loans", response_class=HTMLResponse)
    def loans(request: Request) -> HTMLResponse:
        user = ctx.viewer(request)
        rows = ctx.monitoring_store().list_loans(LIST_LIMIT)
        return render("loans.html", user, rows=rows, ui=loans_summary(rows), limit=LIST_LIMIT)

    @app.get("/loans/{loan_id}", response_class=HTMLResponse)
    def loan_detail(loan_id: str, request: Request) -> HTMLResponse:
        user = ctx.viewer(request)
        return loan_page(user, loan_or_404(loan_id), request=request)

    @app.post("/loans/{loan_id}/replay", response_class=HTMLResponse)
    def replay(loan_id: str, posted: Posted = Depends(ctx.decider_form)) -> HTMLResponse:
        user = posted.user
        loan = loan_or_404(loan_id)
        if loan.get("repaid_at"):
            return loan_page(user, loan, 409, error=_("This loan is repaid. A new replay cannot start."))
        if _payoff_pending(loan):
            return loan_page(user, loan, 409, error=_("Payoff is pending. A new replay cannot start."))
        if replay_in_progress(loan.get("monitoring"), deps.clock()):
            return loan_page(user, loan, 409, error=_("A replay is already in progress."))
        if replay_held(loan.get("monitoring")):
            return loan_page(user, loan, 409, error=_("A new replay can start only after pending decisions and the resume check are done."))
        # 기본값(action=start)은 빼서 보낸다: 배포 순서와 관계없이 이전 오케스트레이터(extra=forbid)도 받는다.
        ctx.queue_servicing(REPLAY_QUEUE, loan, ReplayRequest(loan_id=loan["id"]), exclude_defaults=True)
        return loan_sent(user, loan, _("Sent the %(n)s-week post-loan replay request to the queue. Alerts appear as each week is processed.", n=WEEKS))

    @app.post("/loans/{loan_id}/replay/{action}", response_class=HTMLResponse)
    def replay_resume_or_stop(loan_id: str, action: str, posted: Posted = Depends(ctx.decider_form)) -> HTMLResponse:
        user = posted.user
        if action not in ("resume", "stop"):
            raise HTTPException(404, "unknown replay action")
        loan = loan_or_404(loan_id)
        mon = loan.get("monitoring") or {}
        if mon.get("status") != "awaiting_resume":
            return loan_page(user, loan, 409, error=_("No replay is awaiting a resume check."))
        message = ReplayRequest(loan_id=loan["id"], action=action, replay_id=mon["replay_id"],
                                paused_week=mon["paused_week"] if action == "resume" else None)
        ctx.queue_servicing(REPLAY_QUEUE, loan, message, exclude_none=True)
        weeks_left = WEEKS - (mon.get("paused_week") or 0)
        text = (_("Requested to continue replaying the remaining %(n)s weeks.", n=weeks_left) if action == "resume"
                else _("Requested to end the remaining replay."))
        return loan_sent(user, loan, text)

    @app.post("/loans/{loan_id}/alerts/{alert_id}/restructure", response_class=HTMLResponse)
    def restructure(loan_id: str, alert_id: str, posted: Posted = Depends(ctx.decider_form)) -> HTMLResponse:
        user, form = posted.user, posted.form
        loan = loan_or_404(loan_id)
        alerts = loan_alerts(loan)
        # 대상은 미납 추심 건(rc-) 또는 재조정 요청이 붙은 옛 경보 문서(ew-). 둘 다 문서 id로 찾는다.
        alert = next((a for a in alerts if a.get("id") == alert_id), None)
        if alert is None:
            raise HTTPException(404, "alert not found")
        if (alert.get("restructure") or {}).get("status") != "pending_officer":
            return loan_page(user, loan, 409, alerts=alerts, error=_("No restructure request is awaiting an officer decision."))
        reason = form.get("reason", "").strip()
        try:
            # 심사역 ID는 폼이 아니라 로그인 주체에서만 가져온다.
            message = RestructureDecision(
                loan_id=loan["id"], alert_id=alert_id, decision=form.get("decision", ""),
                officer_id=user.user_id, reason=reason,
            )
        except ValidationError:
            return loan_page(user, loan, 422, alerts=alerts, error=_("The restructuring decision format is invalid."))
        if not reason:
            return loan_page(user, loan, 422, alerts=alerts, error=_("Enter a reason."))
        # kind(기본값 restructure)는 빼서 보낸다: 배포 순서와 관계없이 이전 오케스트레이터(extra=forbid)도 받는다.
        ctx.queue_servicing(RESTRUCTURE_QUEUE, loan, message, exclude_defaults=True)
        return loan_sent(
            user, loan, _("Sent the restructuring decision (%(decision)s) to the queue.", decision=message.decision),
            note=_("Once the decision is applied, choose on the loan page whether to continue the replay.") if replay_held(loan.get("monitoring")) else None,
            alerts=alerts,
        )

    def held_note(loan: dict[str, Any]) -> str | None:
        if replay_held(loan.get("monitoring")):
            return _("If nothing else is pending, choose on the loan page whether to continue the replay.")
        return None

    @app.post("/loans/{loan_id}/cases/{case_id}/proposal", response_class=HTMLResponse)
    def collections_proposal(loan_id: str, case_id: str, posted: Posted = Depends(ctx.decider_form)) -> HTMLResponse:
        """추심 제안 승인·수정·반려. 고객 문구는 보내기 전에 여기서도 같은 규칙으로 검사한다."""
        user, form = posted.user, posted.form
        loan = loan_or_404(loan_id)
        alerts = loan_alerts(loan)
        case = next((a for a in alerts if a.get("id") == case_id and a.get("kind") == "repayment_case"),
                    None)
        if case is None:
            raise HTTPException(404, "case not found")
        proposal = case.get("proposal") or {}
        if proposal.get("status") != "pending_officer":
            return loan_page(user, loan, 409, alerts=alerts, error=_("No collections proposal is awaiting officer approval."))
        if current_quoted_installment(loan, case) is None:
            return loan_page(user, loan, 409, alerts=alerts,
                             error=_("This quote is no longer current. Refresh the loan and review the outstanding balance."))
        decision = form.get("decision", "")
        reason = form.get("reason", "").strip()
        text = form.get("text", "").strip() if decision == "modify" else None
        if decision in ("approve", "modify"):
            send_text = str(proposal.get("text") or "") if text is None else text
            issues = proposal_text_issues(send_text, str(proposal.get("script_id")), decision, RepaymentCase.from_doc(case))
            if issues:
                return loan_page(user, loan, 422, alerts=alerts, error=_("Cannot send the customer message: ") + " ".join(_issue_text(i) for i in issues))
        if decision == "reject" and not reason:
            return loan_page(user, loan, 422, alerts=alerts, error=_("Enter a reason for rejection."))
        include = form.get("include_hardship") == "1" if decision in ("approve", "modify") and proposal.get("hardship") else None
        try:
            message = CollectionsDecision(
                kind="collections", loan_id=loan["id"], case_id=case_id, decision=decision,
                officer_id=user.user_id, text=text, include_hardship=include, reason=reason,
            )
        except ValidationError:
            return loan_page(user, loan, 422, alerts=alerts, error=_("The collections decision format is invalid."))
        ctx.queue_servicing(RESTRUCTURE_QUEUE, loan, message)
        return loan_sent(user, loan, _("Sent the collections proposal decision (%(decision)s) to the queue.", decision=message.decision),
                         note=held_note(loan), alerts=alerts)

    @app.post("/loans/{loan_id}/plan/{change_id}", response_class=HTMLResponse)
    def plan_change(loan_id: str, change_id: str, posted: Posted = Depends(ctx.decider_form)) -> HTMLResponse:
        user, form = posted.user, posted.form
        loan = loan_or_404(loan_id)
        change = (loan.get("repayment") or {}).get("plan_change")
        if not change or change.get("change_id") != change_id:
            raise HTTPException(404, "plan change not found")
        if change.get("status") != "pending_officer":
            return loan_page(user, loan, 409, error=_("No plan change request is awaiting officer approval."))
        reason = form.get("reason", "").strip()
        try:
            message = PlanDecision(
                kind="plan_change", loan_id=loan["id"], change_id=change_id, decision=form.get("decision", ""),
                officer_id=user.user_id, reason=reason,
            )
        except ValidationError:
            return loan_page(user, loan, 422, error=_("The plan change decision format is invalid."))
        if message.decision == "decline" and not reason:
            return loan_page(user, loan, 422, error=_("Enter a reason for rejection."))
        ctx.queue_servicing(RESTRUCTURE_QUEUE, loan, message)
        return loan_sent(user, loan, _("Sent the plan change decision (%(decision)s) to the queue.", decision=message.decision), note=held_note(loan))

    @app.post("/loans/{loan_id}/offer/expire", response_class=HTMLResponse)
    def offer_expire(loan_id: str, posted: Posted = Depends(ctx.decider_form)) -> HTMLResponse:
        """고객 응답 없이 계속: 열린 플랜 제안을 닫는다(그 뒤 고객 선택은 오케스트레이터가 버린다)."""
        user = posted.user
        loan = loan_or_404(loan_id)
        offer = (loan.get("repayment") or {}).get("offer")
        if not offer or offer.get("status") != "open":
            return loan_page(user, loan, 409, error=_("No plan offer is awaiting a customer response."))
        message = OfferExpire(kind="offer_expire", loan_id=loan["id"], offer_id=offer["offer_id"],
                              officer_id=user.user_id)
        ctx.queue_servicing(RESTRUCTURE_QUEUE, loan, message)
        return loan_sent(user, loan, _("Sent plan-offer expiry to the queue to continue without a customer response."), note=held_note(loan))
