"""데이터 수집(L3): 동의 범위 안에서 USD 원천 데이터를 모으고 완결성을 보고한다.

- 수집은 결정적 안전망(safety_net)이 동의 범위 안에서 한다. LLM 수집 에이전트는 쓰지 않는다.
- 완결성(status, missing_sources)은 코드가 계산한다.
- 가명처리 대상(case_entities)은 상호·대표자와 적요 속 이름이다. 다른 단계가 이것으로 가명처리기를 만든다.
"""

import json
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import TypeAdapter, ValidationError

from shared.contracts import ApplicantProfile, Transaction, UsdProduct, UsdTransaction
from shared.usd_source import UsdMarketplace, UsdProfile, UsdSettlement, UsdTaxFiling
from shared.pseudonymize import Pseudonymizer

SOURCES = ("profile", "transactions", "tax", "pg", "marketplace")
SOURCE_SCOPE = {
    "profile": "account",
    "transactions": "account",
    "tax": "tax",
    "pg": "pg",
    "marketplace": "marketplace",
}
REQUIRED = ("profile", "transactions")
MAX_ATTEMPTS = 3
FLAG_AGENT_FALLBACK = "agent_fallback"

_ADAPTERS: dict[str, TypeAdapter[Any]] = {
    "profile": TypeAdapter(UsdProfile), "transactions": TypeAdapter(list[UsdTransaction]),
    "tax": TypeAdapter(list[UsdTaxFiling]), "pg": TypeAdapter(list[UsdSettlement]),
    "marketplace": TypeAdapter(UsdMarketplace),
}
_PAYROLL = re.compile(r"^급여\s+(\S+)$")
_EN_PERSON = re.compile(r"^(?:payroll|salary|owner (?:draw|transfer|withdrawal))[:\s-]+(?:to\s+)?(.+)$", re.I)
_EN_SUPPLIER = re.compile(r"^(.+?) inventory(?: purchase)?$", re.I)
_OWNER = re.compile(r"^(\S+)\s+개인이체$")
_NO_RETRY = ("consent_rejected", "invalid_payload")

class SourceError(Exception):
    """원천 API 실패. status가 None이면 네트워크 오류."""

    def __init__(self, status: int | None, message: str = "") -> None:
        super().__init__(message or f"source error {status}")
        self.status = status


class SourceApi(Protocol):
    def fetch(self, source: str, token: str) -> Any: ...


def case_entities(profile: ApplicantProfile | None, transactions: Sequence[Transaction | UsdTransaction]) -> dict[str, str]:
    """상호·대표자·사업자번호와 적요 속 직원·대표자 이름을 가명 대상(값 → 종류)으로 모은다."""
    entities: dict[str, str] = {}
    if profile is not None:
        entities[profile.business_name] = "BIZNAME"
        entities[profile.representative_name] = "PERSON"
        entities[profile.business_reg_no] = "BIZNO"
    for t in transactions:
        match = _PAYROLL.match(t.description) or _OWNER.match(t.description)
        if isinstance(t, UsdTransaction):
            match = _EN_PERSON.match(t.description) or match
            if supplier := _EN_SUPPLIER.match(t.description):
                entities.setdefault(supplier[1], "BIZNAME")
        if match:
            entities.setdefault(match.group(1), "PERSON")
    return entities


def build_pseudonymizer(
    key: bytes, profile: ApplicantProfile | None, transactions: Sequence[Transaction | UsdTransaction]
) -> Pseudonymizer:
    return Pseudonymizer(key, case_entities(profile, transactions))


class AssemblySession:
    """원천별 수집 상태."""

    def __init__(self, api: SourceApi, token: str, scopes: Collection[str]) -> None:
        self._api = api
        self._token = token
        self._scopes = frozenset(scopes)
        self.data: dict[str, Any] = {}
        self.fetched_by: dict[str, str] = {}
        self.attempts: dict[str, int] = {}
        self.last_error: dict[str, str] = {}

    def consented(self, source: str) -> bool:
        return SOURCE_SCOPE[source] in self._scopes

    def can_retry(self, source: str) -> bool:
        return self.attempts.get(source, 0) < MAX_ATTEMPTS and self.last_error.get(source) not in _NO_RETRY

    def fetch(self, source: str, by: str) -> None:
        self.attempts[source] = self.attempts.get(source, 0) + 1
        try:
            raw = self._api.fetch(source, self._token)
        except SourceError as e:
            self.last_error[source] = "consent_rejected" if e.status in (401, 403) else "unavailable"
            return
        try:
            _ADAPTERS[source].validate_json(json.dumps(raw))
        except (ValidationError, TypeError, ValueError):
            self.last_error[source] = "invalid_payload"
            return
        self.data[source] = raw
        self.fetched_by[source] = by
        self.last_error.pop(source, None)


@dataclass(frozen=True)
class AssemblyResult:
    report: dict[str, Any]
    data: dict[str, Any]


def _records(raw: Any) -> int:
    if raw is None:
        return 0
    return len(raw) if isinstance(raw, list) else 1


def assemble(
    application_id: str,
    *,
    scopes: Collection[str],
    token: str,
    api: SourceApi,
    product: UsdProduct,
) -> AssemblyResult:
    session = AssemblySession(api, token, scopes)
    for source in SOURCES:
        while session.consented(source) and source not in session.data and session.can_retry(source):
            session.fetch(source, "safety_net")

    invalid = [source for source, error in session.last_error.items() if error == "invalid_payload"]
    if invalid:
        raise ValueError(f"Invalid {product.product_version} source payload: {', '.join(invalid)}")

    missing = [s for s in SOURCES if s not in session.data and (session.consented(s) or s in REQUIRED)]
    status = "complete" if all(s in session.data for s in REQUIRED) else "incomplete"

    report = {
        "status": status,
        "missing_sources": missing,
        "sources": {
            s: {
                "consented": session.consented(s),
                "fetched": s in session.data,
                "fetched_by": session.fetched_by.get(s),
                "attempts": session.attempts.get(s, 0),
                "last_error": session.last_error.get(s),
                "records": _records(session.data.get(s)),
            }
            for s in SOURCES
        },
        "agent": None,
        "agent_assessment": None,
        "agent_error": None,
        "flags": [FLAG_AGENT_FALLBACK],
        "conversation_id": None,
    }
    return AssemblyResult(report=report, data=dict(session.data))
