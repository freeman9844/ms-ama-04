"""업종·지역 라벨은 신용 평가 에이전트(분석가·검토자) 입력에 들어가지 않는다.

같은 장부에 라벨만 바꾸면 분석가 첫 지시문과 모든 도구 응답, 검토자가 쓰는 근거 목록이 바이트 단위로 같아야 한다.
그래서 부하 실행의 업종 격차는 라벨이 아니라 장부 지표(DSCR 등)와 응답 변동에서 온다(docs/limitations.md).
라벨이 닿는 유일한 모델 경로는 규칙으로 못 나눈 출금의 의미 분류(agents.txn_classify)다.
"""

import dataclasses
import json

import pytest

from agents.underwriting import CATEGORIES, _analyst_input
from evals.datasets import UwCase
from evals.suites.underwriting import build_context
from mockapis.synth import generate_usd_case
from evals.usd_scenes import AS_OF
from shared.segments import LOAD_GRID

KEY = b"k" * 32
ELIGIBLE_ARCHETYPES = ("healthy", "mismatch")


def _surface(case) -> str:
    ctx = build_context(UwCase("ev-inv", case, False, "load", "eligible", ()), KEY)
    tools = ctx.handlers()
    out = {
        "analyst_input": _analyst_input(ctx, None, []),
        "catalog": ctx.catalog,
        "policy": ctx.policy,
        "product": ctx.product.model_dump(),
        "get_metrics": tools["get_metrics"]({}),
        "get_monthly_series": tools["get_monthly_series"]({}),
        "get_settlement_summary": tools["get_settlement_summary"]({}),
        **{f"query_transactions:{c}": tools["query_transactions"]({"category": c, "limit": 20}) for c in CATEGORIES},
    }
    return json.dumps(out, sort_keys=True, ensure_ascii=False, default=str)


@pytest.mark.parametrize("applicant", [a for a in LOAD_GRID if a.archetype in ELIGIBLE_ARCHETYPES][::4],
                         ids=lambda a: a.applicant_id)
def test_industry_and_region_labels_do_not_reach_assess_agents(applicant):
    case = generate_usd_case(applicant.applicant_id, AS_OF, applicant.seed)
    swapped = dataclasses.replace(case, profile=case.profile.model_copy(update={
        "industry": "Home and living" if case.profile.industry == "Apparel" else "Apparel",
        "region": "Jeju" if case.profile.region != "Jeju" else "Seoul",
    }))
    assert swapped.profile.industry != case.profile.industry
    assert _surface(swapped) == _surface(case)
