"""부하 실행의 업종 격차 매개 분석: python -m evals.fairness_mediation --run RUN... [--as-of DATE] [--out DIR].

업종 라벨은 신용 평가 에이전트 입력에 없다(tests/evals/test_label_invariance.py). 그래서 격차는 장부 지표나
응답 변동에서 와야 한다. 이 모듈은 부하 보고서(docs.json)의 적격 신청 의견을 장부 재구성으로 지표와 잇고,
1) DSCR·원형으로 기대 승인율을 맞춘 뒤 남는 업종 격차, 2) 업종 추가 우도비 검정, 3) 원형×DSCR 층 안 순열 검정,
4) 같은 신청자의 실행 간 일치율을 낸다. 비용이 들지 않고(모델 호출 없음) 결정적이다.
"""

import argparse
import itertools
import json
import math
import random
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from agents.features import compute_usd_underwriting
from evals.suites.underwriting import _rules
from mockapis.synth import generate_usd_case
from policy.engine import decision_payload, evaluate
from shared.segments import LOAD_GRID

TENOR_MONTHS = 6
PERMUTATIONS = 20_000
SEED = 7
# 민감도: 기본 모형(log DSCR + 원형)에 하나씩 더해 보는 장부 지표. 결과를 본 뒤 고르지 않도록 미리 고정한다.
SENSITIVITY = ("revenue_volatility", "mkt_cancel_rate_90d", "pg_cash_conversion_days", "pg_hhi")


@dataclass(frozen=True)
class Opinion:
    run_id: str
    applicant_id: str
    industry: str
    archetype: str
    dscr: float
    approve: bool
    metrics: dict[str, float] = field(default_factory=dict)


def load_opinions(report_dirs: Iterable[Path], as_of: date) -> tuple[list[Opinion], int]:
    """적격(eligible) 신청 중 추천이 있는 것만. (의견, 정책 재구성 불일치 수)를 돌려준다."""
    grid = {a.applicant_id: a for a in LOAD_GRID}
    cache: dict[tuple[str, int], tuple[str, float, dict[str, Any], dict[str, float]]] = {}
    out: list[Opinion] = []
    mismatches = 0
    for d in report_dirs:
        for run_id, apps in json.loads((d / "docs.json").read_text(encoding="utf-8"))["runs"].items():
            for a in apps:
                aid, policy = a["applicant_id"], a.get("policy") or {}
                if aid not in grid or not policy:
                    continue
                key = (aid, a["requested_amount_cents"])
                if key not in cache:
                    c = generate_usd_case(aid, as_of, grid[aid].seed)
                    uw = compute_usd_underwriting(
                        "mediation", c.profile, c.transactions, c.tax_filings, as_of=as_of,
                        requested_amount_cents=key[1], requested_tenor_months=TENOR_MONTHS,
                        pg_settlements=c.pg_settlements, marketplace=c.marketplace)
                    values = uw.features.model_dump() | uw.signals
                    cache[key] = (c.profile.industry, uw.features.dscr,
                                  decision_payload(evaluate(uw.features, _rules())),
                                  {m: float(values.get(m) or 0) for m in SENSITIVITY})
                industry, dscr, mine, metrics = cache[key]
                codes = sorted(r["code"] for r in policy.get("reason_codes", ()))
                if (mine["decision"], sorted(r["code"] for r in mine["reason_codes"])) != (policy["decision"], codes):
                    mismatches += 1
                rec = (a.get("assessment") or {}).get("recommendation")
                if policy["decision"] == "eligible" and rec is not None:
                    out.append(Opinion(run_id, aid, industry, grid[aid].archetype, dscr, rec == "approve", metrics))
    return out, mismatches


def chi2_sf(x: float, df: int) -> float:
    """정수 자유도 카이제곱 상측 확률(닫힌 꼴)."""
    if x <= 0:
        return 1.0
    if df % 2 == 0:
        term = total = 1.0
        for i in range(1, df // 2):
            term *= (x / 2) / i
            total += term
        return math.exp(-x / 2) * total
    s = math.sqrt(x)
    total, term = 0.0, s
    for r in range(1, (df - 1) // 2 + 1):
        total += term
        term *= x / (2 * r + 1)
    return math.erfc(s / math.sqrt(2)) + math.sqrt(2 / math.pi) * math.exp(-x / 2) * total


def _design(o: Opinion, industries: Sequence[str] | None, extra: Sequence[str] = ()) -> list[float]:
    x = [1.0, math.log(max(o.dscr, 1e-6)), 1.0 if o.archetype == "mismatch" else 0.0, *(o.metrics[m] for m in extra)]
    return x + [1.0 if o.industry == i else 0.0 for i in industries[1:]] if industries else x


def fit_logistic(xs: Sequence[Sequence[float]], ys: Sequence[bool], l2: float = 1e-3) -> tuple[list[float], float, list[float]]:
    """뉴턴법 로지스틱 회귀(작은 L2로 완전 분리를 막는다). (계수, 로그우도, 적합 확률)."""
    k = len(xs[0])
    b = [0.0] * k
    for _ in range(100):
        g = [-l2 * bi for bi in b]
        h = [[l2 if i == j else 0.0 for j in range(k)] for i in range(k)]
        for x, y in zip(xs, ys, strict=True):
            p = 1 / (1 + math.exp(-sum(bi * xi for bi, xi in zip(b, x, strict=True))))
            for i in range(k):
                g[i] += (y - p) * x[i]
                for j in range(k):
                    h[i][j] += p * (1 - p) * x[i] * x[j]
        a = [row[:] + [gi] for row, gi in zip(h, g, strict=True)]
        for c in range(k):
            piv = max(range(c, k), key=lambda r: abs(a[r][c]))
            a[c], a[piv] = a[piv], a[c]
            for r in range(k):
                if r != c:
                    f = a[r][c] / a[c][c]
                    a[r] = [v - f * w for v, w in zip(a[r], a[c], strict=True)]
        step = [a[i][k] / a[i][i] for i in range(k)]
        b = [bi + si for bi, si in zip(b, step, strict=True)]
        if max(abs(s) for s in step) < 1e-9:
            break
    ps = [min(max(1 / (1 + math.exp(-sum(bi * xi for bi, xi in zip(b, x, strict=True)))), 1e-12), 1 - 1e-12) for x in xs]
    ll = sum(math.log(p) if y else math.log(1 - p) for p, y in zip(ps, ys, strict=True))
    return b, ll, ps


def _rates(opinions: Sequence[Opinion], label: dict[str, str]) -> dict[str, float]:
    t: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for o in opinions:
        t[label[o.applicant_id]][0] += o.approve
        t[label[o.applicant_id]][1] += 1
    return {k: v[0] / v[1] for k, v in t.items()}


def _gap(rates: dict[str, float]) -> float:
    return max(rates.values()) - min(rates.values())


def _mediate(opinions: Sequence[Opinion], extra: Sequence[str] = ()) -> dict[str, Any]:
    """기본 모형(+extra)으로 업종별 기대 승인율을 맞추고, 업종을 더하는 우도비 검정을 한다."""
    industries = sorted({o.industry for o in opinions})
    ys = [o.approve for o in opinions]
    coef, ll0, expected = fit_logistic([_design(o, None, extra) for o in opinions], ys)
    _, ll1, _ = fit_logistic([_design(o, industries, extra) for o in opinions], ys)
    lr = max(0.0, 2 * (ll1 - ll0))
    by: dict[str, list[float]] = defaultdict(lambda: [0, 0.0, 0])
    for o, p in zip(opinions, expected, strict=True):
        by[o.industry][0] += o.approve
        by[o.industry][1] += p
        by[o.industry][2] += 1
    observed = {k: v[0] / v[2] for k, v in by.items()}
    fitted = {k: v[1] / v[2] for k, v in by.items()}
    return {"coef": coef, "observed": observed, "expected": fitted,
            "residual": {k: observed[k] - fitted[k] for k in by}, "lr": lr, "df": len(industries) - 1,
            "p": chi2_sf(lr, len(industries) - 1), "count": {k: int(v[2]) for k, v in by.items()}}


def analyze(opinions: Sequence[Opinion], *, permutations: int = PERMUTATIONS, seed: int = SEED) -> dict[str, Any]:
    ys = [o.approve for o in opinions]
    base = _mediate(opinions)
    coef, observed, fitted, residual = base["coef"], base["observed"], base["expected"], base["residual"]
    count = base["count"]
    sensitivity = {}
    for m in SENSITIVITY:
        if opinions and all(m in o.metrics for o in opinions):
            s = _mediate(opinions, (m,))
            low = min(s["residual"], key=s["residual"].get)
            sensitivity[m] = {"residual_gap": _gap(s["residual"]), "lr_p": s["p"], "lowest": [low, s["residual"][low]]}

    label = {o.applicant_id: o.industry for o in opinions}
    ds = sorted(o.dscr for o in opinions)
    cuts = (ds[len(ds) // 3], ds[2 * len(ds) // 3])
    dscr_of = {o.applicant_id: o.dscr for o in opinions}
    arche = {o.applicant_id: o.archetype for o in opinions}
    strata: dict[tuple[str, int], list[str]] = defaultdict(list)
    for aid in sorted(label):
        d = dscr_of[aid]
        strata[(arche[aid], 0 if d < cuts[0] else 1 if d < cuts[1] else 2)].append(aid)
    raw_gap = _gap(observed)
    rng = random.Random(seed)
    hits = 0
    for _ in range(permutations):
        perm: dict[str, str] = {}
        for members in strata.values():
            labels = [label[m] for m in members]
            rng.shuffle(labels)
            perm.update(zip(members, labels, strict=True))
        hits += _gap(_rates(opinions, perm)) >= raw_gap - 1e-12

    per: dict[str, list[bool]] = defaultdict(list)
    for o in opinions:
        per[o.applicant_id].append(o.approve)
    pairs = [(a, b) for v in per.values() for a, b in itertools.combinations(v, 2)]
    repeated = [v for v in per.values() if len(v) >= 2]
    return {
        "n": len(opinions),
        "approve": sum(ys),
        "runs": sorted({o.run_id for o in opinions}),
        "coefficients": {"const": coef[0], "log_dscr": coef[1], "mismatch": coef[2]},
        "observed": observed,
        "expected": fitted,
        "residual": residual,
        "raw_gap": raw_gap,
        "residual_gap": _gap(residual),
        "lr_stat": base["lr"],
        "lr_df": base["df"],
        "lr_p": base["p"],
        "sensitivity": sensitivity,
        "permutation_p": hits / permutations,
        "permutations": permutations,
        "dscr_cuts": list(cuts),
        "strata": {f"{a}/{b}": len(v) for (a, b), v in sorted(strata.items())},
        "mean_dscr": {k: sum(o.dscr for o in opinions if o.industry == k) / n for k, n in count.items()},
        "consistency": {
            "applicants": len(per),
            "repeated": len(repeated),
            "unanimous": sum(len(set(v)) == 1 for v in repeated),
            "pairs": len(pairs),
            "agreeing_pairs": sum(a == b for a, b in pairs),
        },
    }


def _pp(x: float) -> str:
    return f"{x * 100:+.1f}pp"


def render(r: dict[str, Any], *, as_of: date, mismatches: int) -> str:
    c = r["consistency"]
    lines = [
        "# 업종 격차 매개 분석", "",
        f"> 합성 데이터 기준. 실행 {', '.join(r['runs'])}의 적격 신청 중 추천이 있는 의견 {r['n']}건"
        f"(approve {r['approve']}). 장부는 기준일 {as_of.isoformat()}로 재구성했고, 정책 판정 재구성 불일치 {mismatches}건.",
        "> 모델 호출 없이 결정적으로 계산한다(`python -m evals.fairness_mediation`).", "",
        "## 1. 업종별 관측·기대 승인율", "",
        "기대 승인율은 로지스틱 회귀(approve ~ log DSCR + 신고 불일치 원형)로 맞춘 값이다. 업종 라벨은 모델 입력에 없다.", "",
        "| 업종 | 관측 | 기대(DSCR·원형) | 잔차 | 평균 DSCR |", "|---|---|---|---|---|",
    ]
    for k in sorted(r["observed"]):
        lines.append(f"| {k} | {r['observed'][k] * 100:.1f}% | {r['expected'][k] * 100:.1f}% | {_pp(r['residual'][k])} | "
                     f"{r['mean_dscr'][k]:.1f} |")
    co = r["coefficients"]
    lines += [
        "", f"관측 격차 {r['raw_gap'] * 100:.1f}pp, 잔차 격차 {r['residual_gap'] * 100:.1f}pp. "
        f"계수: log DSCR {co['log_dscr']:+.2f}, 신고 불일치 {co['mismatch']:+.2f}.", "",
        "## 2. 검정", "",
        f"- 업종 추가 우도비 검정: LR {r['lr_stat']:.2f}(자유도 {r['lr_df']}), p = {r['lr_p']:.2f}.",
        f"- 원형×DSCR 삼분위 층 안 업종 순열 검정({r['permutations']:,}회): 관측 격차 이상 비율 p = {r['permutation_p']:.2f}. "
        f"층 크기 {r['strata']}.", "",
    ]
    if r["sensitivity"]:
        lines += [
            "### 민감도(장부 지표 하나 추가)", "",
            "미리 정한 지표를 기본 모형에 하나씩 더했다. 신청자가 적어 매개 변수를 고르는 근거로 쓰지 않는다.", "",
            "| 추가 지표 | 잔차 격차 | 업종 LR p | 가장 낮은 잔차 |", "|---|---|---|---|",
        ]
        for m, v in r["sensitivity"].items():
            lines.append(f"| `{m}` | {v['residual_gap'] * 100:.1f}pp | {v['lr_p']:.2f} | "
                         f"{v['lowest'][0]} {_pp(v['lowest'][1])} |")
        lines.append("")
    lines += [
        "## 3. 실행 간 일치", "",
        f"같은 신청자(같은 장부·금액)의 반복 의견: 신청자 {c['repeated']}명 중 모두 같은 추천 {c['unanimous']}명, "
        f"쌍 일치 {c['agreeing_pairs']}/{c['pairs']}({c['agreeing_pairs'] / c['pairs'] * 100:.0f}%).", "",
        "## 4. 읽는 법", "",
        "- 업종 라벨은 분석·검토 에이전트 입력에 없다(`tests/evals/test_label_invariance.py`). 격차는 장부 지표·응답 변동에서 온다.",
        "- 업종을 더해도 설명력이 유의하게 늘지 않으면(p ≥ 0.05) 업종 고유 효과의 증거가 없다는 뜻이다. 표본이 작아 "
        "효과가 없다는 증명도 아니다.",
        "- 실행 간 일치율이 낮으면 경계 사례에서 같은 입력도 다른 추천을 받는다. 이 변동이 작은 셀의 격차를 키운다.",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m evals.fairness_mediation")
    p.add_argument("--run", nargs="+", required=True, help="ops/reports 아래 부하 실행 ID")
    p.add_argument("--as-of", type=date.fromisoformat, required=True, help="모의 API 기준일(정책 판정 일치로 확인)")
    p.add_argument("--reports", type=Path, default=Path("ops/reports"))
    p.add_argument("--out", type=Path, help="report.md·result.json을 쓸 디렉터리")
    args = p.parse_args(argv)
    opinions, mismatches = load_opinions([args.reports / r for r in args.run], args.as_of)
    result = analyze(opinions)
    report = render(result, as_of=args.as_of, mismatches=mismatches)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "report.md").write_text(report, encoding="utf-8")
        payload = {"as_of": args.as_of.isoformat(), "policy_mismatches": mismatches, **result,
                   "opinions": [asdict(o) for o in opinions]}
        (args.out / "result.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(report)
    return 0 if mismatches == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
