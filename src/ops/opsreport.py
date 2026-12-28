"""metrics.json → 한국어 보고서(markdown). 모든 숫자는 합성 데이터 기준이다."""
from __future__ import annotations

import math
from typing import Any

from opsmetrics.assess import FIX_SHARE
from opsmetrics.summary import BASIS

# 보고서는 한국어 문서다. opsmetrics.labels는 콘솔 원문(영어)이라 보고서용 한국어 이름을 따로 둔다.
STEP_NAMES = {"consent": "동의", "assemble": "데이터 수집", "classify": "거래 분류", "underwrite": "심사 지표 산출",
              "policy": "정책 판정", "assess": "신용 평가"}
AXIS_NAMES = {"industry": "업종", "region": "지역", "business_age_band": "업력"}
BASIS_NAMES = {BASIS: "합성 데이터 기준"}
ASSESS_CATEGORY_NAMES = {
    "grounding": "근거 검사", "summary": "요약", "approval_score": "점수", "coverage": "검토 누락", "claims": "주장",
    "officer_checks": "확인 항목", "language": "검토 언어", "contract": "출력 계약",
    "analyst_unavailable": "분석가 호출 실패", "reviewer_unavailable": "검토자 호출 실패",
}


def _pct(x: float | None) -> str:
    return "—" if x is None else f"{x * 100:.1f}%"


def _pct_vs(x: float | None, target: float) -> str:
    """목표와 다른 값이 소수 첫째 자리 반올림으로 목표와 같아 보이면(98.97% → 99.0%) 둘째 자리까지 쓴다."""
    if x is not None and x != target and _pct(x) == _pct(target):
        return f"{x * 100:.2f}%"
    return _pct(x)


def _num(x: float | None, nd: int = 1) -> str:
    return "—" if x is None else f"{x:.{nd}f}"


def _usd(x: float | None) -> str:
    return "—" if x is None else f"${x:,.4f}"


def _verdict(met: bool, insufficient: bool) -> str:
    return "표본 부족" if insufficient else ("충족" if met else "미달")


def _all_p95(lat: dict[str, Any]) -> str:
    value = lat.get("p95_all_min")
    if value is None:
        return "—"
    return f"∞(미도달 실패 {lat['failed_unreached']}건)" if math.isinf(value) else f"{value:.1f}분"


def _slo(s: dict[str, Any], overload: bool = False) -> list[str]:
    lat, ag = s["latency"], s["agent_success"]
    lines = [
        "## 1. SLO (과부하 조건, 합격 기준 아님)" if overload else "## 1. SLO", "",
        "| 지표 | 목표 | 측정 | 판정 |", "|---|---|---|---|",
        f"| 접수 → 심사역 대기열 p95(종결 신청 전체, 미도달 실패=∞) | ≤ {lat['target_min']:g}분 | {_all_p95(lat)} "
        f"(도달 건 p95 {_num(lat['p95_min'])}, p50 {_num(lat['p50_min'])}, 최대 {_num(lat['max_min'])}, n={lat['n']}, "
        f"미도달 실패 {lat.get('failed_unreached', '—')}, 처리 중 {lat.get('in_progress', '—')}) | "
        f"{_verdict(lat['met'], lat['insufficient'])} |",
        f"| 에이전트 단계 성공률 | ≥ {_pct(ag['target'])} | {_pct_vs(ag['rate'], ag['target'])} (ok {ag['ok']}/{ag['total']}, "
        f"degraded {ag['degraded']}, failed {ag['failed']}) | {_verdict(ag['met'], ag['total'] == 0)} |",
        "",
    ]
    if "total" in lat:
        lines += [
            f"전체 접수 기준(진행 중 포함): 심사역 도달 {lat['reached']}/{lat['total']} ({_pct(lat['reach_rate'])}) · "
            f"{lat['target_min']:g}분 내 도달 {lat['within_target']}/{lat['total']} ({_pct(lat['within_target_rate'])}) · "
            f"도달 시간 측정 불가 {lat['invalid_timing']}건.",
            "",
        ]
    if "p95_all_min" in lat:
        lines += [
            f"SLO1 판정은 전체 종결 기준 p95입니다. 심사역에 닿지 못한 실패는 무한대 지연으로 넣고, "
            f"철회 {lat['withdrawn_unreached']}건과 처리 중 {lat['in_progress']}건은 분모에서 뺍니다.",
            "",
        ]
    lines += [
        f"미도달 {lat['unreached']}건, 접수 시각 대체 {lat['received_only']}건. p95는 nearest-rank입니다. "
        "표본이 작아 신뢰 구간이 넓고, 용량 시험이 아닙니다. degraded(안전망 경로)는 성공으로 세지 않습니다.",
        "", "| 단계 | ok | degraded | failed |", "|---|---|---|---|",
    ]
    for step, c in sorted(ag["by_step"].items()):
        lines.append(f"| {STEP_NAMES.get(step, step)} | {c['ok']} | {c['degraded']} | {c['failed']} |")
    return lines


def _assess(s: dict[str, Any]) -> list[str]:
    d = s.get("assess_diagnostics")
    if not d:
        return []
    n = d["applications"]
    lines = ["", "### 신용 평가 진단", "",
             f"첫 시도 통과 {d['first_pass']}/{n}({_pct(d['first_pass_rate'])}), "
             f"심사역 도달 {d['reached_officer']}/{n}({_pct(d['reach_rate'])}).", ""]
    if not d["recorded"]:
        return lines + ["시도별 기록 없음(계측 전 실행)."]
    lines += [f"비중은 문제 라운드 {d['problem_rounds']}개 대비입니다(한 라운드가 여러 범주에 들 수 있음). "
              "표본이 작아 경향으로만 읽습니다.", "",
              "| 반려 범주 | 문제 라운드 | 비중 | 수정 대상 |", "|---|---|---|---|"]
    for c, count in d["categories"].items():
        mark = "●" if c in d["fix"] else ""
        lines.append(f"| {ASSESS_CATEGORY_NAMES.get(c, c)} | {count} | {_pct(d['shares'].get(c))} | {mark} |")
    if d["fix"] and all((d["shares"].get(c) or 0) < FIX_SHARE for c in d["fix"]):
        lines += ["", f"{FIX_SHARE:.0%} 이상인 범주가 없어 가장 많은 범주 하나를 수정 대상으로 표시했습니다."]
    else:
        lines += ["", f"수정 대상은 비중 {FIX_SHARE:.0%} 이상인 범주입니다."]
    outcomes = ", ".join(f"{code} {k}" for code, k in d["outcomes"].items()) or "—"
    metric_ids = ", ".join(f"{m}({k})" for m, k in d["top_metric_ids"]) or "—"
    return lines + ["", f"시도 결과: {outcomes}.", f"반려 지표 상위: {metric_ids}."]


def _cost(s: dict[str, Any]) -> list[str]:
    cost, fixed = s["ai_cost"], s["fixed"]
    addon = s.get("ai_addon") or {}
    if addon.get("ratio") is None:
        addon_line = "AI 부대비용: 미측정(수동 고정비 입력이거나 같은 창에 모델 사용료가 없음). 합계/건에 넣지 않았습니다."
    else:
        addon_line = (f"AI 부대비용(Content Safety·Defender for AI 토큰): 같은 창 모델 사용료의 {addon['ratio']:.0%}, "
                      f"신청당 {_usd(addon['per_application_usd'])}.")
    lines = ["", "## 2. 비용", "", "| 모델 | 호출 | 입력 토큰 | 출력 토큰 | 비용 |", "|---|---|---|---|---|"]
    for model, m in sorted(cost["by_model"].items()):
        lines.append(f"| {model} | {m['calls']} | {m['input_tokens']:,} | {m['output_tokens']:,} | {_usd(m['cost_usd'])} |")
    lines += [
        "",
        f"AI 비용 합계 {_usd(cost['total_usd'])}, 신청당 {_usd(cost['per_application_usd'])} "
        f"(캐시 할인 미반영 측정값, 단가 미확인 호출 {cost['unpriced_calls']}건).",
        addon_line,
        f"고정비(월): {_usd(fixed['monthly_usd'])} — {fixed['source']}.",
        "", "| 월 물량 | AI/건 | 부대비용/건 | 고정비/건 | 합계/건 | 수작업 대비 | 대출 1건(USD 6,000) 대비 |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in s["unit_economics"]:
        lines.append(f"| {r['volume']:,} | {_usd(r['ai_usd'])} | {_usd(r.get('addon_usd'))} | {_usd(r['fixed_usd'])} | "
                     f"{_usd(r['total_usd'])} | {_pct(r['vs_manual'])} | {_pct(r['vs_ticket'])} |")
    lines.append("")
    lines.append("수작업 처리 원가 $3,500/건 가정: Mills & McCarthy, HBS Working Paper 15-004 "
                 "(소상공인 대출 1건 처리 원가 $3,000~4,000의 중간값).")
    return lines


def _fairness(s: dict[str, Any]) -> list[str]:
    f = s["fairness"]
    lines = ["", "## 3. 공정성(추천 approve율)", "",
             f"임계값 {f['threshold_pp']:g}pp, 값별 평가 표본 < {f['min_samples']}이면 격차 계산에서 제외합니다."]
    for axis, a in f["axes"].items():
        lines += ["", f"### {AXIS_NAMES.get(axis, axis)}", "",
                  "| 값 | 신청 | 평가 | approve율 | eligible율 | 비고 |", "|---|---|---|---|---|---|"]
        for value, v in a["values"].items():
            lines.append(f"| {value} | {v['n']} | {v['assessed']} | {_pct(v['approve_rate'])} | "
                         f"{_pct(v['eligible_rate'])} | {'표본 부족' if v['insufficient'] else ''} |")
        note = "규칙 R104(업력)로 설명되는 차이 — 경보 대상 아님" if a["policy_explained"] else (
            "**경보: 임계값 초과**" if a["alert"] else "임계값 이내")
        lines += ["", f"격차 {a['gap_pp']:g}pp(eligible {a['eligible_gap_pp']:g}pp), "
                      f"원형 통제 최대 {a['controlled']['max_pp']:g}pp. {note}."]
    return lines


def _faults(faults: list[dict[str, Any]]) -> list[str]:
    if not faults:
        return []
    lines = ["", "## 4. 장애 시나리오"]
    for f in faults:
        reverted = {True: "확인", False: "실패"}.get(f["reverted"], "기록 없음")
        lines += ["", f"### {f['scenario'] or f['run_id']} (run {f['run_id']}, 원복 {reverted})", "",
                  "| 신청 | 상태 | 플래그 | 단계 |", "|---|---|---|---|"]
        for a in f["applications"]:
            steps = ", ".join(f"{s['step']}:{s['outcome']}" for s in a["steps"])
            lines.append(f"| {a['application_id']} | {a['status']} | {', '.join(a['flags']) or '—'} | {steps} |")
        if f["dependencies_error"]:
            lines += ["", f"의존성 조회 실패: {f['dependencies_error']}"]
        elif f["dependencies"] is not None:
            lines += ["", "| 신청 | 대상 | 역할 | 호출 | 실패 |", "|---|---|---|---|---|"]
            for app, rows in f["dependencies"].items():
                for r in rows or [{"target": "—", "role": "—", "total": 0, "failed": 0}]:
                    lines.append(f"| {app} | {r['target']} | {r['role']} | {r['total']} | {r['failed']} |")
    return lines


def _overload(o: dict[str, Any] | None) -> list[str]:
    if not o:
        return []
    fault = o.get("fault") or {}
    reverted = {True: "원복 확인", False: "원복 실패"}.get(fault.get("reverted"), "원복 기록 없음")
    tpm = f"{fault.get('original_tpm') or 0:,} → {fault.get('tpm') or 0:,}"
    lines = ["", "## 5. 과부하 복원력", "",
             f"판정: **{'합격' if o['passed'] else '불합격'}** (기준: 일시 장애로 끝난 신청 0건, "
             "나머지 모든 신청이 심사역 대기 도달 또는 내용 실패로 종료).", "",
             f"{fault.get('product', 'gw-analyst')} TPM {tpm}({reverted}). "
             f"도달 {o['reached']}/{o['submitted']}, 일시 장애 실패 {o['transient_failed']}건, "
             f"그 밖의 미도달 {o['unreached']}건, 재시도 {o['retried']}회, 회복 {o['recovered']}건.", ""]
    if o["content_failed"]:
        lines += ["내용 실패(합격 판정 제외):", "", "| 결과 | 신청 |", "|---|---|"]
        lines += [f"| {k} | {n} |" for k, n in sorted(o["content_failed"].items())]
    else:
        lines.append("내용 실패 없음.")
    if o.get("dependencies_error"):
        return lines + ["", f"의존성 조회 실패: {o['dependencies_error']}"]
    totals: dict[tuple[str, str], list[int]] = {}
    for rows in (o.get("dependencies") or {}).values():
        for r in rows:
            t = totals.setdefault((r["target"], r["role"]), [0, 0, 0])
            t[0], t[1], t[2] = t[0] + r["total"], t[1] + r["failed"], t[2] + r.get("throttled", 0)
    lines += ["", "| 대상 | 역할 | 호출 | 실패 | 429 |", "|---|---|---|---|---|"]
    lines += [f"| {target} | {role} | {n} | {failed} | {throttled} |"
              for (target, role), (n, failed, throttled) in sorted(totals.items())] or ["| — | — | 0 | 0 | 0 |"]
    return lines


def render(data: dict[str, Any]) -> str:
    s = data["summary"]
    lines = [f"# 운영 지표 보고서 — {data['run_id']}", "",
             f"> {BASIS_NAMES.get(s['basis'], s['basis'])}. 신청 {s['applications']}건, 생성 {data['generated_at']}.", ""]
    load = data.get("load") or {}
    if load.get("unreached"):
        ids = ", ".join(f"{u['application_id']}({u['status']})" for u in load["unreached"])
        lines += [f"미도달 {len(load['unreached'])}건: {ids}", ""]
    if load.get("aborted"):
        guard = load.get("guard") or {}
        if guard.get("reason") == "inconclusive":
            lines += ["예산 가드로 제출 중단: 표본 신청이 끝나지 않아 비용을 추정할 수 없음", ""]
        else:
            lines += [f"예산 가드로 제출 중단: 예상 {_usd(guard.get('projected_usd'))}", ""]
    if replays := load.get("replays"):
        counts: dict[str, int] = {}
        for st in (replays.get("status") or {}).values():
            counts[str(st.get("status"))] = counts.get(str(st.get("status")), 0) + 1
        states = ", ".join(f"{k} {n}" for k, n in sorted(counts.items())) or "—"
        lines += [f"혼합 재생 요청 {replays['requested']} · 발송 {len(replays['sent'])} · 상태 {states}"
                  "(신청 대기 종료 시점)", ""]
    overload = data.get("overload")
    lines += (_slo(s, overload=bool(overload)) + _assess(s) + _cost(s) + _fairness(s)
              + _faults(data.get("faults") or []) + _overload(overload))
    return "\n".join(lines) + "\n"
