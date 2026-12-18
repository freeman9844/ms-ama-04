"""심사 분석(Underwriting Analyst)·검토(Reviewer) 에이전트와 반성 루프(스펙 §3.2-2, §3.2-3).

- 정책 엔진 결과는 확정값이다. 에이전트는 신청액 전액에 대한 의견과 근거만 만든다(결정 권한 없음).
- 분석가는 도구(지표·월별 집계·가명 거래 조회)와 Code Interpreter로 근거를 모은다.
- 결정적 grounding 검사 → (통과 시) 검토 에이전트 → 지적 사항을 다음 라운드 입력으로, 최대 3라운드.
- 모델로 가는 모든 문자열은 가명처리한다. Code Interpreter 컨테이너는 실행마다 바로 삭제한다.
- 생성·검토 실패 시 실행 기록만 남기고 의견을 발행하지 않는다.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from agents import usd_language

# 기존 호출자가 이 모듈에서 가져오는 세션, 심사 정의와 근거 타입은 그대로 노출한다.
from agents.agent_session import AgentRunner, TargetCheckpoint, _fn as _fn, _Session
from agents.features import WATCH_METRICS as WATCH_METRICS
from agents.runtime import CONTAINER_TEMPLATE as CONTAINER_TEMPLATE, Register
from agents.underwriting_evidence import (
    MAX_OFFICER_CHECKS as MAX_OFFICER_CHECKS,
    MAX_TXNS as MAX_TXNS,
    OFFICER_CHECK_PREFIXES as OFFICER_CHECK_PREFIXES,
    REQUEST_AND_CAP as REQUEST_AND_CAP,
    REVIEW_CATEGORIES as REVIEW_CATEGORIES,
    UnderwritingContext,
    _analyst_input,
    _review_findings,
    _reviewer_input,
    check_grounding,
)
from agents.underwriting_specs import (
    ANALYST_AGENT as ANALYST_AGENT,
    ANALYST_INSTRUCTIONS as ANALYST_INSTRUCTIONS,
    ANALYST_OUTPUT_SCHEMA as ANALYST_OUTPUT_SCHEMA,
    ANALYST_TOOLS as ANALYST_TOOLS,
    ASSESS_THROTTLE_RETRIES as ASSESS_THROTTLE_RETRIES,
    CATEGORIES as CATEGORIES,
    REVIEWER_AGENT as REVIEWER_AGENT,
    REVIEWER_INSTRUCTIONS as REVIEWER_INSTRUCTIONS,
    REVIEWER_OUTPUT_SCHEMA as REVIEWER_OUTPUT_SCHEMA,
    AnalystDraft,
    CheckVerdict as CheckVerdict,
    DraftCheck as DraftCheck,
    DraftClaim as DraftClaim,
    DraftCounterfactual as DraftCounterfactual,
    ReviewerOutput as ReviewerOutput,
    Verdict as Verdict,
    analyst_spec,
    reviewer_spec,
)
from shared.contracts import (
    APPROVAL_SCORE_BANDS as APPROVAL_SCORE_BANDS,
    EVIDENCE_ID_PATTERN as EVIDENCE_ID_PATTERN,
    Claim,
    Counterfactual,
    OfficerCheck,
    Recommendation as Recommendation,
    ReviewOutcome,
    UsdCreditAssessment,
    UsdProduct as UsdProduct,
    UsdTransaction as UsdTransaction,
)

MAX_ROUNDS = 3
FLAG_ASSESSMENT_UNAVAILABLE = "assessment_unavailable"
FLAG_REVIEW_NOT_PASSED = "review_not_passed"
# record.error_code values. Round-level codes are also what assess_summary records per round.
POLICY_UNKNOWN = "policy_unknown"
ANALYST_UNAVAILABLE = "analyst_unavailable"
REVIEWER_UNAVAILABLE = "reviewer_unavailable"
CONTRACT_INVALID = "contract_invalid"
ROUND_ERROR_CODES = (ANALYST_UNAVAILABLE, REVIEWER_UNAVAILABLE)
ERROR_CODES = frozenset({POLICY_UNKNOWN, *ROUND_ERROR_CODES, CONTRACT_INVALID, FLAG_REVIEW_NOT_PASSED})
# 호출 실패의 종류(record.error_kind, 라운드의 *_error_kind). "permanent"는 기다려도 풀리지 않는 오류다:
# 콘텐츠 차단, 요청 자체의 4xx(408·424·429 제외), 모델 출력 문제(도구 라운드 한도·스키마 불일치).
# 나머지(연결·읽기 오류, 429, 424, 5xx, 응답 상태 오류, 예상치 못한 예외)는 "transient"로 두어 여정이 기다렸다 다시 한다.
ERROR_TRANSIENT = "transient"
ERROR_PERMANENT = "permanent"
_PERMANENT_ERROR = re.compile(r"^content_blocked:|: HTTP 4(?!08|24|29)\d\d\b|도구 호출 라운드 한도|출력이 스키마와 맞지 않음")


@dataclass
class AssessmentResult:
    assessment: UsdCreditAssessment | None
    flags: list[str]
    record: dict[str, Any]
    conversations: list[str]
    containers: list[dict[str, Any]]


def error_kind(error: str | None) -> str:
    """에이전트 호출 오류 문구를 일시 장애와 영구 오류로 가른다. 모르는 문구는 일시 장애로 본다."""
    return ERROR_PERMANENT if error and _PERMANENT_ERROR.search(error) else ERROR_TRANSIENT


def _error_code(last: Mapping[str, Any]) -> str:
    if "analyst_error" in last:
        return ANALYST_UNAVAILABLE
    if "reviewer_error" in last:
        return REVIEWER_UNAVAILABLE
    return CONTRACT_INVALID if last.get("contract_issues") else FLAG_REVIEW_NOT_PASSED


def _to_assessment(
    draft: AnalystDraft,
    ctx: UnderwritingContext,
    rounds: int,
    models: dict[str, str],
) -> UsdCreditAssessment:
    return UsdCreditAssessment(
        **ctx.product.model_dump(),
        schema_version="2",
        application_id=ctx.application_id,
        recommendation=draft.recommendation,
        approval_score=draft.approval_score,
        summary=draft.summary,
        claims=tuple(Claim(**c.model_dump()) for c in draft.claims),
        counterfactuals=tuple(Counterfactual(**cf.model_dump()) for cf in draft.counterfactuals),
        officer_checks=tuple(OfficerCheck(**chk.model_dump(), supported=True) for chk in draft.officer_checks),
        review=ReviewOutcome(passed=True, rounds=rounds),
        models=models,
    )


def assess(
    ctx: UnderwritingContext,
    *,
    runner: AgentRunner,
    analyst_model: str,
    reviewer_model: str,
    max_rounds: int = MAX_ROUNDS,
    checkpoint: TargetCheckpoint | None = None,
    register: Register | None = None,
    analyst_code_runtime: str = "foundry",
) -> AssessmentResult:
    session = _Session(runner, checkpoint, register)
    analyst, reviewer = analyst_spec(analyst_model, analyst_code_runtime), reviewer_spec(reviewer_model)
    models = {"analyst": analyst_model, "reviewer": reviewer_model}
    if ctx.policy.get("decision") not in ("eligible", "refer", "ineligible"):
        if checkpoint:
            checkpoint([], [], True)  # No remote call was attempted.
        record = {"rounds": [], "models": models, "error": "Unknown policy decision", "error_code": POLICY_UNKNOWN}
        return AssessmentResult(None, [FLAG_ASSESSMENT_UNAVAILABLE], record, [], [])
    draft: AnalystDraft | None = None
    issues: list[str] = []
    rounds: list[dict[str, Any]] = []
    assessment = None

    for n in range(1, max_rounds + 1):
        entry: dict[str, Any] = {"round": n}
        rounds.append(entry)
        run, error = session.run(analyst, _analyst_input(ctx, draft, issues), ctx.handlers())
        if run is None:
            entry["analyst_error"] = ANALYST_UNAVAILABLE
            entry["analyst_error_kind"] = error_kind(error)
            break
        entry["analyst"] = usd_language.run_record(run, ctx.product)
        draft = run.output
        issues = check_grounding(draft, ctx)
        entry["grounding_issues"] = issues
        if issues:
            continue
        review, error = session.run(reviewer, _reviewer_input(ctx, draft), {})
        if review is None:
            entry["reviewer_error"] = REVIEWER_UNAVAILABLE
            entry["reviewer_error_kind"] = error_kind(error)
            break
        entry["reviewer"] = usd_language.run_record(review, ctx.product)
        issues, entry["review_codes"] = _review_findings(draft, review.output)
        entry["review_issues"] = issues
        if not issues:
            try:
                assessment = _to_assessment(draft, ctx, n, models)
            except ValidationError as exc:
                issues = [f"{e['loc']}: {e['msg']}" for e in exc.errors()]
                entry["contract_issues"] = issues
                continue
            break

    record = {"rounds": rounds, "models": models}
    flags = [] if assessment else [FLAG_ASSESSMENT_UNAVAILABLE]
    if assessment is None:
        last = rounds[-1] if rounds else {}
        record["error_code"] = _error_code(last)
        if record["error_code"] in ROUND_ERROR_CODES:
            record["error_kind"] = last.get("analyst_error_kind") or last.get("reviewer_error_kind")
    if draft is not None and assessment is None:
        record["error"] = "The opinion did not pass grounding or independent review."
        flags.append(FLAG_REVIEW_NOT_PASSED)
    return AssessmentResult(assessment, flags, record, session.conversations, session.containers)
