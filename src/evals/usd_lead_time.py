"""USD 조기경보 선행 일수 백테스트. 모델을 부르지 않는다(결정적 탐지기 단계 사다리).

python -m evals.usd_lead_time [--weeks 26] [--seeds 3] [--horizons 13,26,39,52] [--out DIR]

현행 규칙이 승인하는 셀러마다 9개 사후 시나리오를 얹고, 충격 시점을 0·28·56일 늦춰(STABLE은 0일만) `weeks`주를
재생한다. 연체 대리 지표는 첫 미납 회차다(관찰 기간 안 상환일에 `i{n}` 상환 거래가 없으면 잔액 부족으로 미납).
경보일은 그 단계가 처음 나온 주의 마지막 날이다. 선행 일수 = 첫 미납 상환일 - 첫 경보일이며, 미납 당일이나 그
뒤의 경보는 놓친 것으로 센다. 지속 경보 선행 일수는 미납 직전까지 끊기지 않고 이어진 경보 구간의 시작일로 잰다.
미납 없는 경로의 경보는 현금흐름 충격이 있었는지(STABLE·MARKET_BLIP은 무충격)와 마지막 주에 정상으로
돌아왔는지(회복)로 나눈다.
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
from policy.rules import current_usd_rules
from shared.contracts import Decision
from shared.repayment import due_dates


WEEKS = 26
SEEDS = 3
ONSET_SHIFTS = (0, 28, 56)
HORIZONS = (13, 26, 39, 52)
LEVELS = {"watch": ("watch", "medium", "high"), "medium": ("medium", "high"), "high": ("high",)}
BENIGN = frozenset({postloan.FlowScenario.STABLE.value, postloan.FlowScenario.MARKET_BLIP.value})
CALM = ("normal", "resolved")


class PathResult(NamedTuple):
    seller: str
    scenario: str
    seed: int
    first_miss: date | None
    alerts: dict[str, date | None]
    onset_shift: int = 0
    live: dict[str, date | None] = {}  # 미납 직전까지 이어진 경보 구간의 시작일
    final_stage: str = "normal"

    def lead(self, level: str, live: bool = False) -> int | None:
        at = (self.live if live else self.alerts).get(level)
        if self.first_miss is None or at is None or at >= self.first_miss:
            return None
        return (self.first_miss - at).days

    @property
    def recovered(self) -> bool:
        return self.final_stage in CALM


def eligible_sellers(as_of: date = us.AS_OF) -> list[str]:
    rules = current_usd_rules("usd-v1")
    out = []
    for seller in us._cases(as_of):
        uw = us.underwrite_at(seller, as_of)
        if explain(uw.features, rules).decision.decision == Decision.ELIGIBLE:
            out.append(seller)
    return out


def _live_alerts(lines: list[dict], start: date, miss: date | None) -> dict[str, date | None]:
    out: dict[str, date | None] = {}
    for level, stages in LEVELS.items():
        began = None
        for ln in lines:
            end = start + timedelta(days=7 * ln["week"] - 1)
            if miss is None or end >= miss:
                break
            began = (began or end) if ln["stage"] in stages else None
        out[level] = began if miss else None
    return out


def run_path(seller: str, scenario: postloan.FlowScenario, seed: int, weeks: int = WEEKS,
             onset_shift: int = 0) -> PathResult:
    scene = us.prepare(seller, scenario=scenario, seed=seed, weeks=weeks, onset_shift=onset_shift)
    start, horizon_end = scene.flow.start, scene.flow.start + timedelta(days=7 * weeks - 1)
    paid = {t.scheduled_item_key for t in scene.flow.transactions if t.scheduled_item_key}
    dues = due_dates(start, (scene.flow.end - start).days + 1)
    first_miss = next((d for n, d in enumerate(dues, 1) if d <= horizon_end and f"i{n}" not in paid), None)
    lines = us._replay(seller, us._fallback, True, us.AS_OF, last_week=weeks, scene=scene)
    alerts = {
        level: next((start + timedelta(days=7 * ln["week"] - 1) for ln in lines if ln["stage"] in stages), None)
        for level, stages in LEVELS.items()
    }
    return PathResult(seller, scenario.value, seed, first_miss, alerts, onset_shift,
                      _live_alerts(lines, start, first_miss), lines[-1]["stage"] if lines else "normal")


def _stats(leads: list[int]) -> dict:
    return {"mean": round(statistics.mean(leads), 1) if leads else None,
            "median": statistics.median(leads) if leads else None,
            "min": min(leads, default=None), "max": max(leads, default=None)}


def _rate(n: int, d: int) -> float | None:
    return round(n / d, 3) if d else None


def summarize(paths: list[PathResult]) -> dict:
    pos = [p for p in paths if p.first_miss]
    neg = [p for p in paths if not p.first_miss]
    benign = [p for p in neg if p.scenario in BENIGN]
    levels = {}
    for level in LEVELS:
        leads = [x for p in pos if (x := p.lead(level)) is not None]
        live = [x for p in pos if (x := p.lead(level, live=True)) is not None]
        alerted = [p for p in neg if p.alerts[level]]
        stress = [p for p in alerted if p.scenario not in BENIGN]
        tp, fp, fb = len(leads), len(alerted), len(alerted) - len(stress)
        first, cont = _stats(leads), _stats(live)
        levels[level] = {
            "detected_before_miss": tp, "recall": _rate(tp, len(pos)),
            "alerted_without_miss": fp, "false_alarm_rate": _rate(fp, len(neg)),
            "precision": _rate(tp, tp + fp),
            "mean_lead_days": first["mean"], "median_lead_days": first["median"],
            "min_lead_days": first["min"], "max_lead_days": first["max"],
            "live_detected": len(live), "live_mean_lead_days": cont["mean"], "live_median_lead_days": cont["median"],
            "stress_no_miss": len(stress), "stress_recovered": sum(p.recovered for p in stress),
            "benign_alerts": fb, "benign_false_alarm_rate": _rate(fb, len(benign)),
            "shock_share": _rate(tp + len(stress), tp + fp),
        }
    by_scenario: dict[str, dict] = {}
    by_shift: dict[int, dict] = {}
    for p in paths:
        for key, table in ((p.scenario, by_scenario), (p.onset_shift, by_shift)):
            s = table.setdefault(key, {"paths": 0, "missed": 0, "watch": 0, "medium": 0, "recovered": 0,
                                       "leads": [], "live": []})
            s["paths"] += 1
            s["missed"] += bool(p.first_miss)
            s["watch"] += bool(p.alerts["watch"])
            s["medium"] += bool(p.alerts["medium"])
            s["recovered"] += bool(not p.first_miss and p.alerts["watch"] and p.recovered)
            if (x := p.lead("watch")) is not None:
                s["leads"].append(x)
            if (x := p.lead("watch", live=True)) is not None:
                s["live"].append(x)
    for table in (by_scenario, by_shift):
        for s in table.values():
            leads, live = s.pop("leads"), s.pop("live")
            s["mean_lead_days_watch"] = _stats(leads)["mean"]
            s["live_mean_lead_days_watch"] = _stats(live)["mean"]
    return {"paths": len(paths), "with_missed_installment": len(pos), "without_missed_installment": len(neg),
            "benign_without_miss": len(benign), "levels": levels, "by_scenario": by_scenario,
            "by_shift": {str(k): v for k, v in sorted(by_shift.items())}}


def _plan(sellers: list[str], seeds: int, shifts: tuple[int, ...]) -> list[tuple]:
    # MISSED_DEBIT는 자금 악화가 아닌 운영 장애(출금 동의 누락)라 선행 일수를 잴 대상이 아니다.
    scenarios = [sc for sc in postloan.FlowScenario if sc is not postloan.FlowScenario.MISSED_DEBIT]
    return [(s, sc, us.SEED + i, shift) for s in sellers for sc in scenarios
            for shift in (shifts if sc is not postloan.FlowScenario.STABLE else shifts[:1]) for i in range(seeds)]


def backtest(weeks: int = WEEKS, seeds: int = SEEDS, shifts: tuple[int, ...] = ONSET_SHIFTS) -> dict:
    sellers = eligible_sellers()
    paths = [run_path(s, sc, seed, weeks, shift) for s, sc, seed, shift in _plan(sellers, seeds, shifts)]
    return {"weeks": weeks, "seeds": [us.SEED + i for i in range(seeds)], "onset_shifts": list(shifts),
            "sellers": sellers, "summary": summarize(paths),
            "paths": [{"seller": p.seller, "scenario": p.scenario, "seed": p.seed, "onset_shift": p.onset_shift,
                       "first_miss": p.first_miss and p.first_miss.isoformat(),
                       **{f"first_{k}": v and v.isoformat() for k, v in p.alerts.items()},
                       "lead_watch": p.lead("watch"), "lead_medium": p.lead("medium"),
                       "live_lead_watch": p.lead("watch", live=True), "final_stage": p.final_stage}
                      for p in paths]}


def horizon_row(result: dict) -> dict:
    s = result["summary"]
    w, h = s["levels"]["watch"], s["levels"]["high"]
    return {"weeks": result["weeks"], "missed": s["with_missed_installment"], "watch_recall": w["recall"],
            "watch_mean_lead_days": w["mean_lead_days"], "watch_live_mean_lead_days": w["live_mean_lead_days"],
            "watch_precision": w["precision"], "watch_shock_share": w["shock_share"],
            "watch_benign_false_alarm_rate": w["benign_false_alarm_rate"], "high_precision": h["precision"]}


def _fmt(v) -> str:
    return "—" if v is None else str(v)


def render(result: dict) -> str:
    s = result["summary"]
    shifts = "·".join(map(str, result.get("onset_shifts", [0])))
    out = [f"# USD 조기경보 선행 일수 백테스트 ({result['weeks']}주, 시드 {', '.join(map(str, result['seeds']))})", "",
           f"경로 {s['paths']}개 = 현행 규칙 승인 셀러 {len(result['sellers'])}명 × 시나리오 9개 × 충격 시점 {shifts}일 "
           f"늦춤(stable은 0일만) × 시드 {len(result['seeds'])}개. 첫 미납 경로 {s['with_missed_installment']}개, "
           f"미납 없는 경로 {s['without_missed_installment']}개(그중 무충격 stable·market_blip "
           f"{s['benign_without_miss']}개). 결정적 탐지기 단계 사다리, 모델 호출 없음.", "",
           "- 선행 일수(첫 경보): 첫 미납 상환일 - 그 단계 첫 경보 주의 마지막 날. 미납 당일·이후 경보는 놓친 것으로 센다.",
           "- 지속 경보 선행 일수: 미납 직전 주까지 끊기지 않고 이어진 경보 구간의 시작일로 잰다(충격 전 일시 경보 제외).",
           "- 정밀도(미납 기준): 경보 경로 중 관찰 기간 안에 미납한 비율. 충격 경로 비율: 경보 경로 중 미납했거나 "
           "현금흐름 충격 시나리오였던 비율. 무충격 오경보율: stable·market_blip 무미납 경로 중 경보가 난 비율.",
           "- 회복: 미납 없이 경보가 났고 마지막 주 단계가 normal·resolved로 돌아온 경로.", "",
           "| 경보 기준 | 미납 전 탐지 | 재현율 | 평균 선행(첫 경보) | 중앙값 | 최소\\~최대 | 지속 경보 탐지 | "
           "평균 선행(지속 경보) | 정밀도(미납 기준) | 충격 경로 비율 | 무충격 오경보율 |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    for level, m in s["levels"].items():
        n = s["with_missed_installment"]
        out.append(f"| {level} 이상 | {m['detected_before_miss']}/{n} | {_fmt(m['recall'])} | "
                   f"{_fmt(m['mean_lead_days'])} | {_fmt(m['median_lead_days'])} | "
                   f"{_fmt(m['min_lead_days'])}\\~{_fmt(m['max_lead_days'])} | {m['live_detected']}/{n} | "
                   f"{_fmt(m['live_mean_lead_days'])} | {_fmt(m['precision'])} | {_fmt(m['shock_share'])} | "
                   f"{m['benign_alerts']}/{s['benign_without_miss']} = {_fmt(m['benign_false_alarm_rate'])} |")
    out += ["", "미납 없는 경로의 경보 분해", "",
            "| 경보 기준 | 미납 없는 경보 | 충격·회복 | 충격·미회복 | 무충격(오경보) |", "|---|---|---|---|---|"]
    for level, m in s["levels"].items():
        out.append(f"| {level} 이상 | {m['alerted_without_miss']} | {m['stress_recovered']} | "
                   f"{m['stress_no_miss'] - m['stress_recovered']} | {m['benign_alerts']} |")
    out += ["", "| 시나리오 | 경로 | 첫 미납 | watch 이상 경보 | medium 이상 경보 | 미납 없이 회복 | "
            "평균 선행(watch, 첫 경보) | 평균 선행(watch, 지속) |", "|---|---|---|---|---|---|---|---|"]
    for name, m in s["by_scenario"].items():
        out.append(f"| {name} | {m['paths']} | {m['missed']} | {m['watch']} | {m['medium']} | {m['recovered']} | "
                   f"{_fmt(m['mean_lead_days_watch'])} | {_fmt(m['live_mean_lead_days_watch'])} |")
    out += ["", "| 충격 시점 늦춤(일) | 경로 | 첫 미납 | watch 이상 경보 | 평균 선행(watch, 첫 경보) | "
            "평균 선행(watch, 지속) |", "|---|---|---|---|---|---|"]
    for shift, m in s["by_shift"].items():
        out.append(f"| {shift} | {m['paths']} | {m['missed']} | {m['watch']} | {_fmt(m['mean_lead_days_watch'])} | "
                   f"{_fmt(m['live_mean_lead_days_watch'])} |")
    if rows := result.get("horizons"):
        out += ["", "관찰 기간 민감도(같은 경로, 기간만 바꿈)", "",
                "| 관찰 기간 | 첫 미납 경로 | watch 재현율 | 평균 선행(첫 경보) | 평균 선행(지속) | 정밀도(미납 기준) | "
                "충격 경로 비율 | 무충격 오경보율 | high 정밀도 |", "|---|---|---|---|---|---|---|---|---|"]
        for r in rows:
            out.append(f"| {r['weeks']}주 | {r['missed']} | {_fmt(r['watch_recall'])} | "
                       f"{_fmt(r['watch_mean_lead_days'])} | {_fmt(r['watch_live_mean_lead_days'])} | "
                       f"{_fmt(r['watch_precision'])} | {_fmt(r['watch_shock_share'])} | "
                       f"{_fmt(r['watch_benign_false_alarm_rate'])} | {_fmt(r['high_precision'])} |")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m evals.usd_lead_time")
    ap.add_argument("--weeks", type=int, default=WEEKS)
    ap.add_argument("--seeds", type=int, default=SEEDS)
    ap.add_argument("--horizons", default=",".join(map(str, HORIZONS)),
                    help="관찰 기간 민감도 표의 주 수(쉼표 구분). 빈 값이면 생략한다")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(argv)
    result = backtest(args.weeks, args.seeds)
    horizons = [int(w) for w in args.horizons.split(",") if w.strip()]
    if horizons:
        result["horizons"] = [horizon_row(result if w == args.weeks else backtest(w, args.seeds))
                              for w in sorted(set(horizons))]
    text = render(result)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "metrics.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        (args.out / "report.md").write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
