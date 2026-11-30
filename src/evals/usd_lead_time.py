"""USD 조기경보 선행 일수 백테스트. 모델을 부르지 않는다(결정적 탐지기 단계 사다리).

python -m evals.usd_lead_time [--weeks 26] [--seeds 3] [--out DIR]

usd-v2가 승인하는 셀러마다 7개 사후 시나리오를 얹어 `weeks`주를 재생한다. 연체 대리 지표는 첫 미납
회차다(상환일에 `i{n}` 상환 거래가 없으면 잔액 부족으로 미납). 경보일은 그 단계가 처음 나온 주의 마지막
날이다. 선행 일수 = 첫 미납 상환일 - 첫 경보일이며, 미납 당일이나 그 뒤의 경보는 놓친 것으로 센다.
"""

import argparse
import json
import statistics
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import NamedTuple

from evals import usd_scenes as us
from mockapis import postloan
from policy.engine import explain
from policy.rules import rules_for_version
from shared.contracts import Decision
from shared.repayment import due_dates

WEEKS = 26
SEEDS = 3
LEVELS = {"watch": ("watch", "medium", "high"), "medium": ("medium", "high"), "high": ("high",)}


class PathResult(NamedTuple):
    seller: str
    scenario: str
    seed: int
    first_miss: date | None
    alerts: dict[str, date | None]

    def lead(self, level: str) -> int | None:
        at = self.alerts[level]
        if self.first_miss is None or at is None or at >= self.first_miss:
            return None
        return (self.first_miss - at).days


def eligible_sellers(as_of: date = us.AS_OF) -> list[str]:
    out = []
    for seller in us._cases(as_of):
        uw = us.underwrite_at(seller, as_of)
        if explain(uw.features, rules_for_version("usd-v2")).decision.decision == Decision.ELIGIBLE:
            out.append(seller)
    return out


def run_path(seller: str, scenario: postloan.FlowScenario, seed: int, weeks: int = WEEKS) -> PathResult:
    scene = us.prepare(seller, scenario=scenario, seed=seed, weeks=weeks)
    start = scene.flow.start
    paid = {t.scheduled_item_key for t in scene.flow.transactions if t.scheduled_item_key}
    dues = due_dates(start, max(postloan.POSTLOAN_DAYS, 7 * weeks))
    first_miss = next((d for n, d in enumerate(dues, 1) if f"i{n}" not in paid), None)
    lines = us._replay(seller, us._fallback, True, us.AS_OF, last_week=weeks, scene=scene)
    alerts = {
        level: next((start + timedelta(days=7 * ln["week"] - 1) for ln in lines if ln["stage"] in stages), None)
        for level, stages in LEVELS.items()
    }
    return PathResult(seller, scenario.value, seed, first_miss, alerts)


def summarize(paths: list[PathResult]) -> dict:
    pos = [p for p in paths if p.first_miss]
    neg = [p for p in paths if not p.first_miss]
    levels = {}
    for level in LEVELS:
        leads = [x for p in pos if (x := p.lead(level)) is not None]
        tp, fp = len(leads), sum(1 for p in neg if p.alerts[level])
        levels[level] = {
            "detected_before_miss": tp, "recall": round(tp / len(pos), 3) if pos else None,
            "alerted_without_miss": fp, "false_alarm_rate": round(fp / len(neg), 3) if neg else None,
            "precision": round(tp / (tp + fp), 3) if tp + fp else None,
            "mean_lead_days": round(statistics.mean(leads), 1) if leads else None,
            "median_lead_days": statistics.median(leads) if leads else None,
            "min_lead_days": min(leads, default=None), "max_lead_days": max(leads, default=None),
        }
    by_scenario: dict[str, dict] = {}
    for p in paths:
        s = by_scenario.setdefault(p.scenario, {"paths": 0, "missed": 0, "watch": 0, "medium": 0, "leads": []})
        s["paths"] += 1
        s["missed"] += bool(p.first_miss)
        s["watch"] += bool(p.alerts["watch"])
        s["medium"] += bool(p.alerts["medium"])
        if (x := p.lead("watch")) is not None:
            s["leads"].append(x)
    for s in by_scenario.values():
        leads = s.pop("leads")
        s["mean_lead_days_watch"] = round(statistics.mean(leads), 1) if leads else None
    return {"paths": len(paths), "with_missed_installment": len(pos), "without_missed_installment": len(neg),
            "levels": levels, "by_scenario": by_scenario}


def backtest(weeks: int = WEEKS, seeds: int = SEEDS) -> dict:
    sellers = eligible_sellers()
    paths = [run_path(s, sc, us.SEED + i, weeks)
             for s in sellers for sc in postloan.FlowScenario for i in range(seeds)]
    return {"weeks": weeks, "seeds": [us.SEED + i for i in range(seeds)], "sellers": sellers,
            "summary": summarize(paths),
            "paths": [{"seller": p.seller, "scenario": p.scenario, "seed": p.seed,
                       "first_miss": p.first_miss and p.first_miss.isoformat(),
                       **{f"first_{k}": v and v.isoformat() for k, v in p.alerts.items()},
                       "lead_watch": p.lead("watch"), "lead_medium": p.lead("medium")} for p in paths]}


def _fmt(v) -> str:
    return "—" if v is None else str(v)


def render(result: dict) -> str:
    s = result["summary"]
    out = [f"# USD 조기경보 선행 일수 백테스트 ({result['weeks']}주, 시드 {', '.join(map(str, result['seeds']))})", "",
           f"경로 {s['paths']}개 = usd-v2 승인 셀러 {len(result['sellers'])}명 × 시나리오 7개 × 시드 "
           f"{len(result['seeds'])}개. 첫 미납 경로 {s['with_missed_installment']}개, 미납 없는 경로 "
           f"{s['without_missed_installment']}개. 결정적 탐지기 단계 사다리, 모델 호출 없음.", "",
           "미납 없는 경로의 경보는 26주 안에 회복한 스트레스(정산 보류·반품 급증·원가 상승 등)도 포함하므로 "
           "모두 오탐은 아니다.", "",
           "| 경보 기준 | 미납 전 탐지 | 재현율 | 미납 없는 경로 경보 | 그 비율 | 정밀도 | 평균 선행 일수 | 중앙값 | 최소\\~최대 |",
           "|---|---|---|---|---|---|---|---|---|"]
    for level, m in s["levels"].items():
        out.append(f"| {level} 이상 | {m['detected_before_miss']}/{s['with_missed_installment']} | {_fmt(m['recall'])} | "
                   f"{m['alerted_without_miss']}/{s['without_missed_installment']} | {_fmt(m['false_alarm_rate'])} | "
                   f"{_fmt(m['precision'])} | {_fmt(m['mean_lead_days'])} | {_fmt(m['median_lead_days'])} | "
                   f"{_fmt(m['min_lead_days'])}\\~{_fmt(m['max_lead_days'])} |")
    out += ["", "| 시나리오 | 경로 | 첫 미납 | watch 이상 경보 | medium 이상 경보 | 평균 선행 일수(watch) |",
            "|---|---|---|---|---|---|"]
    for name, m in s["by_scenario"].items():
        out.append(f"| {name} | {m['paths']} | {m['missed']} | {m['watch']} | {m['medium']} | "
                   f"{_fmt(m['mean_lead_days_watch'])} |")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m evals.usd_lead_time")
    ap.add_argument("--weeks", type=int, default=WEEKS)
    ap.add_argument("--seeds", type=int, default=SEEDS)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(argv)
    result = backtest(args.weeks, args.seeds)
    text = render(result)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "metrics.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        (args.out / "report.md").write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
