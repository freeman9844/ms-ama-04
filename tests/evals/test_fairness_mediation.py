import pytest

from evals.fairness_mediation import Opinion, analyze, chi2_sf


@pytest.mark.parametrize(("x", "df", "p"), [(3.841, 1, 0.05), (5.991, 2, 0.05), (11.070, 5, 0.05), (13.277, 4, 0.01)])
def test_chi2_sf_matches_table(x, df, p):
    assert chi2_sf(x, df) == pytest.approx(p, abs=5e-4)


def _op(aid, industry, dscr, approve, run="r1", archetype="healthy"):
    return Opinion(run, aid, industry, archetype, dscr, approve)


def test_gap_fully_mediated_by_dscr_is_not_attributed_to_industry():
    # 업종 A는 DSCR이 낮고 B는 높다. 승인은 DSCR만으로 정해진다(라벨 효과 없음).
    ops = []
    for i, d in enumerate((1.5, 2, 2.5, 3, 3.5, 6, 2.2, 2.8)):
        ops.append(_op(f"a{i}", "A", d, d >= 3))
    for i, d in enumerate((2.5, 3.2, 4, 6, 8, 10, 2.1, 12)):
        ops.append(_op(f"b{i}", "B", d, d >= 3))
    r = analyze(ops, permutations=2000)
    assert r["raw_gap"] > 0.3
    assert r["residual_gap"] < r["raw_gap"] / 2
    assert r["lr_p"] > 0.2


def test_sensitivity_adds_one_ledger_metric_and_skips_missing():
    # pg_hhi만 있는 의견: 다른 지표는 건너뛴다. 승인을 pg_hhi가 설명하면 업종 잔차가 줄어든다.
    ops = []
    for ind, hhi in (("A", (0.9, 0.8, 0.85, 0.3, 0.9, 0.2)), ("B", (0.2, 0.3, 0.25, 0.9, 0.1, 0.3))):
        for i, h in enumerate(hhi):
            ops.append(Opinion("r1", f"{ind}{i}", ind, "healthy", 3.0 + i * 0.1, h < 0.5, {"pg_hhi": h}))
    r = analyze(ops, permutations=10)
    assert set(r["sensitivity"]) == {"pg_hhi"}
    s = r["sensitivity"]["pg_hhi"]
    assert s["residual_gap"] < r["residual_gap"]
    assert s["lowest"][0] in {"A", "B"}


def test_consistency_counts_repeated_opinions_per_applicant():
    ops = [_op("a", "A", 3, True, "r1"), _op("a", "A", 3, False, "r2"), _op("a", "A", 3, True, "r3"),
           _op("b", "B", 5, True, "r1"), _op("b", "B", 5, True, "r2"), _op("c", "B", 4, False, "r1")]
    c = analyze(ops, permutations=10)["consistency"]
    assert c == {"applicants": 3, "repeated": 2, "unanimous": 1, "pairs": 4, "agreeing_pairs": 2}
