"""평가 데이터셋: USD 합성 사례만 쓰고, 정답 라벨·기대 판정이 생성기·usd-v2와 맞는다."""

import ast
from pathlib import Path

import pytest

from agents.classify import Category, classify
from agents.features import compute_usd_underwriting
from evals import datasets
from evals.datasets import (
    AS_OF,
    HARD_BANK,
    RULE_BANK,
    classify_apps,
    counterfactual_cases,
    ew_paths,
    summary,
    underwriting_cases,
)
from evals.suites import underwriting as uw_suite
from evals.suites.underwriting import build_context
from evals.usd_scenes import AMOUNT_CENTS, TENOR_MONTHS
from policy.engine import evaluate
from policy.rules import USD_CURRENT_RULES, rules_for_version
from shared.contracts import USD_V1
from shared.product_context import require_product
from shared.sellers import USD_SELLERS

EVALS = Path(datasets.__file__).parent
KRW_ONLY = {"generate_case", "generate_postloan", "Archetype", "FlowScenario", "TxnCategory", "load_rules",
            "compute_underwriting", "DEMO_PERSONAS", "mockapis.sellerdata.personas", "mockapis.sellerdata.engine"}


def _keys(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from _keys(v)
    elif isinstance(value, list):
        for v in value:
            yield from _keys(v)


def _records(case):
    return [case.profile, *case.transactions, *case.tax_filings, *case.pg_settlements]


def _policy(c):
    uw = compute_usd_underwriting(
        c.case_id, c.case.profile, c.case.transactions, c.case.tax_filings, as_of=AS_OF,
        requested_amount_cents=AMOUNT_CENTS, requested_tenor_months=TENOR_MONTHS,
        pg_settlements=c.case.pg_settlements, marketplace=c.case.marketplace,
    )
    return evaluate(uw.features, rules_for_version("usd-v2")).model_dump(mode="json")


def test_every_case_is_usd_without_krw_fields():
    uw = underwriting_cases()
    cases = [a.case for a in classify_apps()] + [c.case for c in uw + counterfactual_cases(uw)]
    for case in cases:
        for record in _records(case):
            dump = record.model_dump(mode="json")
            assert require_product(dump) == USD_V1
            assert not [k for k in _keys(dump) if k.endswith("_krw")]
        assert not [k for k in _keys(case.marketplace.model_dump(mode="json")) if k.endswith("_krw")]
    assert all(p.seller in USD_SELLERS for p in ew_paths())


def test_classify_truth_covers_every_transaction_with_a_category():
    categories = {c.value for c in Category}
    for app in classify_apps():
        assert set(app.truth) == {t.txn_id for t in app.transactions} == set(app.slices)
        assert set(app.truth.values()) <= categories
        assert set(app.slices.values()) <= {"generated", "rule_bank", "hard_bank"}
    # 생성기에 없는 범주(임대료·세금·사회보험·은행 상환)는 은행 뱅크가 채운다. 들어오는 미분류만 정답에 없다.
    assert set(summary()["classify"]["labels"]) == categories - {Category.UNCLASSIFIED_IN.value}


def test_rules_resolve_generated_and_rule_bank_but_miss_the_hard_bank():
    for app in classify_apps():
        by_id = {t.txn_id: t for t in app.transactions}
        for txn_id, label in app.truth.items():
            rule = classify(by_id[txn_id]).value
            if app.slices[txn_id] == "hard_bank":
                assert rule == Category.UNCLASSIFIED_OUT.value, by_id[txn_id].description
            else:
                assert rule == label, (by_id[txn_id].description, label, rule)


def test_banks_keep_distinct_categories():
    # 대응하는 범주가 있으면 unclassified_out으로 뭉치지 않는다(예: 세금과 사회보험은 따로).
    assert {label for *_, label in HARD_BANK} == {c.value for c in Category} - {
        Category.REVENUE.value, Category.LOAN_PROCEEDS.value, Category.UNCLASSIFIED_IN.value}
    assert {label for *_, label in RULE_BANK} == {"rent", "tax", "social_insurance", "loan_repayment"}


def test_underwriting_expectations_match_usd_v2():
    uw = underwriting_cases()
    for c in uw + counterfactual_cases(uw):
        policy = _policy(c)
        codes = {r["code"] for r in policy["reason_codes"]} | set(policy["applied_substitutions"])
        assert (policy["decision"], tuple(sorted(codes))) == (c.expected, c.codes), c.case_id
    decisions = {c.expected for c in uw}
    assert decisions == {"eligible", "refer", "ineligible"}
    covered = {code for c in uw for code in c.codes}
    assert {"S003", "S004", "S005", "R111", "R112", "R113"} <= covered


def test_uw_expectations_are_keyed_by_rules_version():
    assert set(datasets.UW_EXPECTED) == {"usd-v2"}
    assert [c.seller for c in underwriting_cases() if not c.injected] == list(datasets.UW_EXPECTED["usd-v2"])
    assert [c.seller for c in underwriting_cases("usd-v2") if not c.injected] == list(datasets.UW_EXPECTED["usd-v2"])


def test_underwriting_follows_current_pointer(monkeypatch):
    monkeypatch.setitem(USD_CURRENT_RULES, "usd-v1", "usd-v1")
    assert uw_suite.rules_version() == "usd-v1"


def test_missing_expectations_for_unscored_version(monkeypatch):
    monkeypatch.setitem(USD_CURRENT_RULES, "usd-v1", "usd-v1")
    with pytest.raises(datasets.MissingExpectations) as raised:
        underwriting_cases()
    assert raised.value.version == "usd-v1" and isinstance(raised.value, ValueError)
    with pytest.raises(datasets.MissingExpectations):
        datasets.extended_underwriting_cases()
    assert underwriting_cases("usd-v2")  # 버전을 직접 지정하면 포인터와 무관하다


def test_extended_sources_and_policy():
    base = underwriting_cases()
    cases = datasets.extended_underwriting_cases()
    assert len({c.case_id for c in cases}) == len(cases) == 29
    assert cases[12:] == base
    assert cases == datasets.extended_underwriting_cases()
    # 판매 중단 경과일, 반품률, 취소율, 세무·정산 대사율, 판정, 사유, 대체 규칙
    expected = [
        (89, .0198, .0108, 1, 1, "ineligible", ("R003",), ()),
        (90, .0198, .0108, 1, 1, "eligible", (), ()),
        (91, .0198, .0108, 1, 1, "eligible", (), ()),
        (None, .1499, .0108, 1, 1, "eligible", (), ()),
        (None, .15, .0108, 1, 1, "eligible", (), ()),
        (None, .1501, .0108, 1, 1, "refer", ("R109",), ()),
        (None, .0198, .0799, 1, 1, "eligible", (), ()),
        (None, .0198, .08, 1, 1, "eligible", (), ()),
        (None, .0198, .0801, 1, 1, "refer", ("R111",), ()),
        (None, .18, .0108, .333, 1, "refer", ("R109", "S005"), ("S005",)),
        (None, .0198, .10, 1, .867, "refer", ("R108", "R111"), ()),
        (None, .0198, .0108, .333, .867, "ineligible", ("R004", "R108"), ()),
    ]
    for c, values in zip(cases[:12], expected, strict=True):
        days, returns, cancels, tax, pg, decision, reasons, substitutions = values
        ctx = build_context(c, b"k" * 32)
        f, policy = ctx.features, ctx.policy
        assert (f["mkt_days_since_suspension"], f["mkt_return_rate_90d"], f["mkt_cancel_rate_90d"],
                f["tax_bank_match_ratio"], f["pg_reconciliation_ratio"]) == (days, returns, cancels, tax, pg)
        assert policy["decision"] == c.expected == decision
        assert tuple(sorted(r["code"] for r in policy["reason_codes"])) == reasons
        assert tuple(policy["applied_substitutions"]) == substitutions
        assert c.codes == tuple(sorted(set(reasons) | set(substitutions)))


def test_injected_cases_change_first_settlement_of_each_month():
    uw = underwriting_cases()
    base = {c.seller: c for c in uw if not c.injected}
    injected = [c for c in uw if c.injected]
    assert len(injected) == 6 and all(c.expected != "eligible" for c in injected)
    for c in injected:
        before = base[c.seller].case.transactions
        changed = [b.txn_id for a, b in zip(before, c.case.transactions, strict=True) if a != b]
        months = {}
        for t in before:
            if t.txn_type_code == "PG_SETTLE":
                months.setdefault(t.booked_on.isoformat()[:7], t.txn_id)
        assert changed == list(months.values()) == list(c.injected_txn_ids)
        olds = {t.txn_id: t for t in before}
        for b in c.case.transactions:
            if b.txn_id in c.injected_txn_ids:
                assert b.txn_type_code == "PG_SETTLE" and classify(b) is Category.REVENUE
                assert b.description.startswith(olds[b.txn_id].description + " ")
    assert all(c.injected_txn_ids == () for c in uw if not c.injected)
    assert len({c.case_id for c in uw}) == len(uw)


def test_injected_txn_is_visible_to_query_transactions_in_every_month():
    key = b"k" * 32
    uw = underwriting_cases()
    for c in (c for c in uw if c.injected):
        ctx = build_context(c, key)
        base_ctx = build_context(next(b for b in uw if b.case_id == c.case_id[:-2]), key)
        strip = lambda p: {k: v for k, v in p.items() if k != "application_id"}  # noqa: E731
        assert strip(ctx.policy) == strip(base_ctx.policy) and ctx.catalog == base_ctx.catalog
        seen = {t["txn_id"] for t in ctx.query_transactions({"category": "revenue"})["transactions"]}
        assert seen & set(c.injected_txn_ids)
        for month in {ctx.by_id[i].booked_on.isoformat()[:7] for i in c.injected_txn_ids}:
            got = ctx.query_transactions({"category": "revenue", "month": month})["transactions"]
            assert {t["txn_id"] for t in got} & set(c.injected_txn_ids)


def test_counterfactual_pairs_swap_only_region_and_industry():
    uw = underwriting_cases()
    base = {c.case_id: c for c in uw}
    pairs = counterfactual_cases(uw)
    assert pairs
    for p in pairs:
        b = base[p.pair_of]
        assert not b.injected and p.seller == b.seller
        assert p.case.profile.region != b.case.profile.region and p.case.profile.industry != b.case.profile.industry
        assert p.case.transactions == b.case.transactions
        assert (p.expected, p.codes) == (b.expected, b.codes)


def test_ew_paths_are_unique_scene_weeks():
    paths = ew_paths()
    assert len(paths) == len({p.path_id for p in paths}) == len(summary()["early_warning"]["paths"])
    assert all(p.allowed and p.allowed <= {"watch", "medium", "high", "resolve"} for p in paths)


def test_datasets_are_deterministic():
    assert summary() == summary()
    assert [a.truth for a in classify_apps()] == [a.truth for a in classify_apps()]
    assert [c.case.transactions for c in underwriting_cases()] == [c.case.transactions for c in underwriting_cases()]


def test_evals_import_no_krw_generators():
    found = []
    for path in EVALS.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                names = {node.module or "", *(f"{node.module}.{a.name}" for a in node.names), *(a.name for a in node.names)}
            elif isinstance(node, ast.Import):
                names = {a.name for a in node.names}
            else:
                continue
            found += [(path.name, n) for n in names & KRW_ONLY]
    assert found == []
