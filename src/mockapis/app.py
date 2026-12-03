"""Mock MyData·국세청·PG·마켓플레이스 API(USD 상품). 데이터 접근마다 동의 토큰을 검증한다."""

from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import FastAPI, Header, HTTPException, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from mockapis.consent import AuthorityUnavailable, ConsentError, ConsentRegistry, GrantAuthority, issue_token, verify_token
from mockapis.demo import FlowStore
from mockapis.postloan import UsdPostLoanFlow
from mockapis.synth import UsdCase
from shared.contracts import USD_V1, ConsentScope, UsdConsentGrant, UsdProduct, UsdTransaction
from shared.usd_source import UsdMarketFlow, UsdMarketplace, UsdPgFlow, UsdProfile, UsdSettlement, UsdTaxFiling

AuthHeader = Annotated[str | None, Header()]


class UsdConsentRequest(UsdProduct):
    model_config = ConfigDict(extra="forbid")

    applicant_id: str = Field(min_length=1)
    scopes: list[ConsentScope] = Field(min_length=1)
    purpose: str = Field(min_length=1)
    ttl_days: int = Field(default=90, ge=1, le=365)


class UsdConsentResponse(UsdProduct):
    consent_id: str
    token: str
    expires_at: datetime


class UsdTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scopes: list[ConsentScope]


FAULT_MODES = ("none", "unavailable", "flaky")


class FaultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["none", "unavailable", "flaky"]


def _error(status: int, code: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code})


def _within(day: date, start: date | None, end: date | None) -> bool:
    return (start is None or start <= day) and (end is None or day <= end)


def create_app(
    flows: FlowStore,
    secret: bytes,
    clock: Callable[[], datetime],
    fault: str = "none",
    *, registry: GrantAuthority | None = None,
) -> FastAPI:
    if fault not in FAULT_MODES:
        raise ValueError(f"FAULT_MODE: {fault}")
    app = FastAPI(title="Mock MyData/Tax/PG API")
    registry = registry if registry is not None else ConsentRegistry()

    @app.exception_handler(AuthorityUnavailable)
    async def authority_unavailable(request, exc):
        return JSONResponse({"detail": {"code": "unavailable"}}, status_code=503)
    state = {"fault": fault}
    # flaky: (동의, 경로)마다 첫 요청만 503
    seen: set[tuple[str, str]] = set()

    def authorize(authorization: str | None, scope: ConsentScope, path: str) -> UsdCase:
        if state["fault"] == "unavailable":
            raise _error(503, "unavailable")
        if not authorization or not authorization.startswith("Bearer "):
            raise _error(401, "invalid")
        token = authorization.removeprefix("Bearer ")
        try:
            grant = verify_token(token, secret, scope, clock())
            if not registry.active(grant.consent_id):
                raise ConsentError("revoked")
        except ConsentError as exc:
            raise _error(403 if exc.code == "scope" else 401, exc.code) from None
        if state["fault"] == "flaky" and (grant.consent_id, path) not in seen:
            seen.add((grant.consent_id, path))
            raise _error(503, "flaky")
        # 상품 메타가 없는 옛 토큰은 USD 데이터에 접근할 수 없다.
        case = flows.usd_case(grant.applicant_id) if isinstance(grant, UsdConsentGrant) else None
        if case is None:
            raise _error(404, "unknown_applicant")
        return case

    def loan_flow(case: UsdCase, amount_cents, installment_cents, loan_id, tenor_months) -> UsdPostLoanFlow:
        try:
            flow = flows.usd_flow(case.profile.applicant_id, loan_id, amount_cents, installment_cents, tenor_months)
        except ValueError:
            raise _error(422, "loan_terms") from None
        if flow is None:
            raise _error(404, "no_flow")
        return flow

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/consents", status_code=201)
    def create_consent(req: UsdConsentRequest) -> UsdConsentResponse:
        if flows.usd_case(req.applicant_id) is None:
            raise _error(404, "unknown_applicant")
        grant = registry.grant(req.applicant_id, req.scopes, req.purpose, timedelta(days=req.ttl_days), clock(),
                               USD_V1)
        return UsdConsentResponse(**USD_V1.model_dump(), consent_id=grant.consent_id,
                                  token=issue_token(grant, secret), expires_at=grant.expires_at)

    @app.post("/consents/{consent_id}/token")
    def reissue_token(consent_id: str, req: UsdTokenRequest) -> UsdConsentResponse:
        """같은 동의에 대해 범위만 좁힌 토큰을 다시 서명한다(사후 감시가 심사 동의를 재사용)."""
        if state["fault"] == "unavailable":
            raise _error(503, "unavailable")
        grant = registry.get(consent_id)
        if not isinstance(grant, UsdConsentGrant):
            raise _error(404, "unknown_consent")
        if not registry.active(consent_id):
            raise _error(401, "revoked")
        if clock() >= grant.expires_at:
            raise _error(401, "expired")
        if not req.scopes or not set(req.scopes) <= grant.scopes:
            raise _error(403, "scope")
        narrowed = grant.model_copy(update={"scopes": frozenset(req.scopes)})
        return UsdConsentResponse(**USD_V1.model_dump(), consent_id=consent_id,
                                  token=issue_token(narrowed, secret), expires_at=grant.expires_at)

    @app.post("/consents/{consent_id}/revoke", status_code=204)
    def revoke_consent(consent_id: str) -> Response:
        if not registry.revoke(consent_id):
            raise _error(404, "unknown_consent")
        return Response(status_code=204)

    @app.get("/mydata/profile")
    def get_profile(authorization: AuthHeader = None) -> UsdProfile:
        return authorize(authorization, ConsentScope.ACCOUNT, "/mydata/profile").profile

    @app.get("/mydata/transactions")
    def get_transactions(authorization: AuthHeader = None) -> list[UsdTransaction]:
        return list(authorize(authorization, ConsentScope.ACCOUNT, "/mydata/transactions").transactions)

    @app.get("/mydata/flow")
    def get_flow(
        authorization: AuthHeader = None,
        start: date | None = None,
        end: date | None = None,
        amount_cents: int | None = None, installment_cents: int | None = None, loan_id: str | None = None,
        tenor_months: int | None = None,
    ) -> list[UsdTransaction]:
        """대출 실행 이후 거래(조기경보 재생용). start·end는 포함 구간이다."""
        case = authorize(authorization, ConsentScope.ACCOUNT, "/mydata/flow")
        flow = loan_flow(case, amount_cents, installment_cents, loan_id, tenor_months)
        return [t for t in flow.transactions if _within(t.booked_on, start, end)]

    @app.get("/pg/flow")
    def get_pg_flow(
        authorization: AuthHeader = None,
        start: date | None = None,
        end: date | None = None,
        amount_cents: int | None = None, installment_cents: int | None = None, loan_id: str | None = None,
        tenor_months: int | None = None,
    ) -> UsdPgFlow:
        """대출 실행 이후 PG 정산·주문 원장(조기경보 재생용). start·end는 settled_on/order_on 포함 구간이다."""
        case = authorize(authorization, ConsentScope.PG, "/pg/flow")
        flow = loan_flow(case, amount_cents, installment_cents, loan_id, tenor_months)
        return UsdPgFlow(**USD_V1.model_dump(),
                         settlements=tuple(s for s in flow.pg_settlements if _within(s.settled_on, start, end)),
                         orders=tuple(o for o in flow.orders if _within(o.order_on, start, end)),
                         prior_year_orders=flow.prior_year_orders)

    @app.get("/marketplace/flow")
    def get_marketplace_flow(
        authorization: AuthHeader = None,
        start: date | None = None,
        end: date | None = None,
        amount_cents: int | None = None, installment_cents: int | None = None, loan_id: str | None = None,
        tenor_months: int | None = None,
    ) -> UsdMarketFlow:
        """대출 실행 이후 주간 마켓 스냅샷(조기경보 재생용). start·end는 week_end 포함 구간이다."""
        case = authorize(authorization, ConsentScope.MARKETPLACE, "/marketplace/flow")
        flow = loan_flow(case, amount_cents, installment_cents, loan_id, tenor_months)
        return UsdMarketFlow(**USD_V1.model_dump(),
                             weeks=tuple(w for w in flow.market_weeks if _within(w.week_end, start, end)))

    @app.get("/tax/filings")
    def get_tax_filings(authorization: AuthHeader = None) -> list[UsdTaxFiling]:
        return list(authorize(authorization, ConsentScope.TAX, "/tax/filings").tax_filings)

    @app.get("/pg/settlements")
    def get_pg_settlements(authorization: AuthHeader = None) -> list[UsdSettlement]:
        return list(authorize(authorization, ConsentScope.PG, "/pg/settlements").pg_settlements)

    @app.get("/marketplace/store")
    def get_marketplace_store(authorization: AuthHeader = None) -> UsdMarketplace:
        return authorize(authorization, ConsentScope.MARKETPLACE, "/marketplace/store").marketplace

    @app.post("/admin/faults", status_code=204)
    def set_fault(req: FaultRequest) -> Response:
        state["fault"] = req.mode
        seen.clear()
        return Response(status_code=204)

    return app


def demo_app(*, registry: GrantAuthority | None = None):
    import os
    from mockapis.demo import KST, load_secret, resolve_as_of

    return create_app(FlowStore(resolve_as_of()), load_secret(), lambda: datetime.now(KST),
                      fault=os.environ.get("FAULT_MODE", "none"), registry=registry)
