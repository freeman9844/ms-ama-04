"""Policy Engine HTTP API. stateless이며 입력 검증 실패 시 422로 fail-closed 한다.

USD 규정(`usd-v1`·`usd-v2`)만 싣는다. 신청의 `product_version`이 현행 규정에 없으면 400이다.
"""

from typing import Any

from fastapi import Body, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from policy.engine import decision_payload, evaluate
from policy.rules import current_usd_rules
from policy.store import RulesIntegrityError, RulesUnavailable, default_store
from shared.contracts import USD_V1, UsdCashFlowFeatures

FAULT_MODES = ("none", "unavailable")


def create_app(fault: str = "none") -> FastAPI:
    if fault not in FAULT_MODES:
        raise ValueError(f"FAULT_MODE: {fault}")
    # 규칙 저장소 환경 변수 설정 실수는 기동 시점에 ValueError로 드러나게 한다.
    default_store()
    app = FastAPI(title="Policy Engine")

    if fault == "unavailable":

        @app.middleware("http")
        async def unavailable(request: Request, call_next):
            if request.url.path == "/v1/decisions":
                return JSONResponse({"code": "unavailable"}, status_code=503)
            return await call_next(request)

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        # 규칙 저장소 장애로 헬스 프로브가 컨테이너를 재시작시키지 않게 항상 200을 준다.
        try:
            version = current_usd_rules(USD_V1.product_version).version
        except (RulesUnavailable, RulesIntegrityError, ValueError):
            version = None
        status = default_store().status()
        return {"status": "ok", "rules_version": version, "rules_source": status["source"],
                "rules_stale": status["stale"]}

    @app.post("/v1/decisions")
    def decide(payload: dict[str, Any] = Body(...)):
        version = payload.get("product_version")
        unsupported = JSONResponse({"code": "unsupported_product_version", "product_version": version},
                                   status_code=400)
        if not isinstance(version, str):
            return unsupported
        try:
            rules = current_usd_rules(version)
        except ValueError:
            return unsupported
        except (RulesUnavailable, RulesIntegrityError):
            return JSONResponse({"code": "rules_unavailable"}, status_code=503)
        try:
            features = UsdCashFlowFeatures.model_validate(payload)
        except ValidationError as e:
            raise RequestValidationError(e.errors(include_url=False)) from e
        decision = evaluate(features, rules).model_copy(
            update={"rules_sha256": default_store().sha256_of(rules.version)})
        return decision_payload(decision)

    return app
