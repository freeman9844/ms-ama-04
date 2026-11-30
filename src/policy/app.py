"""Policy Engine HTTP API. stateless이며 입력 검증 실패 시 422로 fail-closed 한다.

USD 규정(`usd-v1`·`usd-v2`)만 싣는다. 신청의 `product_version`이 현행 규정에 없으면 400이다.
"""

from typing import Any

from fastapi import Body, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from policy.engine import decision_payload, evaluate
from policy.rules import USD_CURRENT_RULES, current_usd_rules
from shared.contracts import USD_V1, UsdCashFlowFeatures

FAULT_MODES = ("none", "unavailable")


def create_app(fault: str = "none") -> FastAPI:
    if fault not in FAULT_MODES:
        raise ValueError(f"FAULT_MODE: {fault}")
    app = FastAPI(title="Policy Engine")

    if fault == "unavailable":

        @app.middleware("http")
        async def unavailable(request: Request, call_next):
            if request.url.path == "/v1/decisions":
                return JSONResponse({"code": "unavailable"}, status_code=503)
            return await call_next(request)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "rules_version": current_usd_rules(USD_V1.product_version).version}

    @app.post("/v1/decisions")
    def decide(payload: dict[str, Any] = Body(...)):
        version = payload.get("product_version")
        if not isinstance(version, str) or version not in USD_CURRENT_RULES:
            return JSONResponse({"code": "unsupported_product_version", "product_version": version}, status_code=400)
        try:
            features = UsdCashFlowFeatures.model_validate(payload)
        except ValidationError as e:
            raise RequestValidationError(e.errors(include_url=False)) from e
        return decision_payload(evaluate(features, current_usd_rules(features.product_version)))

    return app
