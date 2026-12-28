"""운영 지표 Job 본체. 큐에 신청을 넣고, 심사역 대기열 도달을 기다린 뒤, 투영 문서를 남긴다.

평가 이미지에서 돈다(ops·journey 패키지 없음). 출력은 evals.transport.emit으로 로그에 싣는다.
"""

import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from opsmetrics.cost import ai_cost
from opsmetrics.projection import project
from shared.contracts import USD_V1
from shared.portfolio import in_portfolio
from shared.segments import LOAD_GRID

# 부하 격자 밖 신청자(submit 모드)의 신청 금액(센트, USD 장면과 같은 $5,000). 격자 신청자는 격자 금액을 쓴다.
DEFAULT_AMOUNT_CENTS = 500_000
_LOAD_AMOUNTS = {a.applicant_id: a.requested_amount_cents for a in LOAD_GRID}
TENOR_MONTHS = 6
MAX_COUNT = len(LOAD_GRID)
GUARD_SAMPLE = 3
BUDGET_GUARD_USD = 8.0
# OPS_BUDGET_USD로 가드를 올릴 수 있는 상한. 오타로 가드가 사실상 꺼지는 것을 막는다.
MAX_BUDGET_USD = 30.0
POLL_S = 15
SOURCES = ("load", "fault")
_RUN_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
# journey.models.APPLICATION_ID_PATTERN. 어긋난 메시지는 진입점이 경고만 남기고 버린다.
_APPLICATION_ID = re.compile(r"^[a-z0-9][a-z0-9-]{2,62}$")


class Queue(Protocol):
    def send(self, body: str) -> None: ...


class Store(Protocol):
    def by_run(self, run_id: str) -> list[dict[str, Any]]: ...

    def replayable_loans(self, limit: int) -> list[dict[str, Any]]: ...

    def loans(self, ids: list[str]) -> list[dict[str, Any]]: ...


class ReplayQueue(Protocol):
    def send(self, loan: dict[str, Any]) -> None: ...


# 혼합 부하에 섞는 사후 재생 상한. 재생 1건이 26주 메시지를 내므로 신청 48건과 함께 워커를 채우기에 충분하다.
MAX_REPLAYS = 20
# 새 재생을 받는 모니터링 상태(콘솔 재생 버튼과 같은 조건). 없음(처음)도 받는다.
REPLAYABLE_STATUSES = frozenset({"completed", "failed", "stopped"})
# 재생 시작 단계에서 영구히 막힌 오류(동의 원장 없음, 동의 종료). 다시 보내도 같은 이유로 끝난다.
DEAD_REPLAY_ERRORS = frozenset({"consent_reissue_unavailable", "monitoring_consent_ended"})


def replayable(loan: Mapping[str, Any]) -> bool:
    mon = loan.get("monitoring") or {}
    return (in_portfolio(dict(loan)) and not loan.get("repaid_at") and not mon.get("payoff_pending")
            and (not mon or mon.get("status") in REPLAYABLE_STATUSES)
            and mon.get("error") not in DEAD_REPLAY_ERRORS)


@dataclass(frozen=True)
class Config:
    mode: str
    run_id: str
    count: int
    interval_s: float
    applicants: tuple[str, ...]
    source: str
    run_ids: tuple[str, ...]
    wait_s: float
    out_dir: Path
    budget_usd: float = BUDGET_GUARD_USD
    replays: int = 0


def _csv(value: str | None) -> tuple[str, ...]:
    return tuple(v.strip() for v in (value or "").split(",") if v.strip())


def config_from_env(env: Mapping[str, str], out_dir: Path = Path("/tmp/ops")) -> Config:
    mode = env.get("OPS_MODE", "")
    if mode not in ("load", "submit", "collect"):
        raise ValueError(f"OPS_MODE: {mode}")
    run_id = env.get("OPS_RUN_ID", "")
    if not _RUN_ID.match(run_id):
        raise ValueError("OPS_RUN_ID")
    count = int(env.get("OPS_COUNT", MAX_COUNT))
    if not 1 <= count <= MAX_COUNT:
        raise ValueError(f"OPS_COUNT 1~{MAX_COUNT}")
    run_ids = _csv(env.get("OPS_RUN_IDS"))
    if not all(_RUN_ID.match(r) for r in run_ids):
        raise ValueError("OPS_RUN_IDS")
    if mode == "collect" and not run_ids:
        raise ValueError("OPS_RUN_IDS 필요(collect)")
    applicants = _csv(env.get("OPS_APPLICANTS"))
    if mode == "submit" and not applicants:
        raise ValueError("OPS_APPLICANTS 필요(submit)")
    source = env.get("OPS_SOURCE", "load")
    if source not in SOURCES:
        raise ValueError(f"OPS_SOURCE: {source}")
    if mode != "collect":
        # 번호가 가장 큰(가장 긴) application_id까지 진입 패턴을 만족해야 한다.
        last = count if mode == "load" else len(applicants)
        if not _APPLICATION_ID.match(message(run_id, last, "", datetime.now(UTC), source)["application_id"]):
            raise ValueError("OPS_RUN_ID: application_id 패턴 위반")
    budget_usd = float(env.get("OPS_BUDGET_USD", BUDGET_GUARD_USD))
    if not 0 < budget_usd <= MAX_BUDGET_USD:
        raise ValueError(f"OPS_BUDGET_USD 0~{MAX_BUDGET_USD:g}")
    replays = int(env.get("OPS_REPLAYS", 0))
    if not 0 <= replays <= MAX_REPLAYS or (replays and mode != "load"):
        raise ValueError(f"OPS_REPLAYS 0~{MAX_REPLAYS}(load 모드만)")
    # 대기 기본값 1500초: 최악 2·대기 + 47·15초 = 3705초가 job-ops replicaTimeout(5400초) 안에 든다.
    return Config(
        mode=mode, run_id=run_id, count=count, interval_s=float(env.get("OPS_INTERVAL_S", 15)),
        applicants=applicants, source=source,
        run_ids=run_ids, wait_s=float(env.get("OPS_WAIT_S", 1500)), out_dir=out_dir, budget_usd=budget_usd,
        replays=replays,
    )


def message(run_id: str, i: int, applicant_id: str, now: datetime, source: str) -> dict[str, Any]:
    return {
        **USD_V1.model_dump(),
        "application_id": f"{run_id.lower()}-{i:02d}",
        "applicant_id": applicant_id,
        "requested_amount_cents": _LOAD_AMOUNTS.get(applicant_id, DEFAULT_AMOUNT_CENTS),
        "requested_tenor_months": TENOR_MONTHS,
        "submitted_at": now.isoformat(),
        "source": source,
        "run_id": run_id,
    }


def done(doc: dict[str, Any]) -> bool:
    return doc.get("status") == "failed" or any(
        t.get("status") == "awaiting_officer" for t in doc.get("timeline") or []
    )


def _wait(store: Store, run_id: str, ids: set[str], deadline: datetime, clock, sleep) -> list[dict[str, Any]]:
    while True:
        docs = [d for d in store.by_run(run_id) if d.get("application_id") in ids]
        if len(docs) == len(ids) and all(done(d) for d in docs):
            return docs
        if clock() >= deadline:
            return docs
        sleep(POLL_S)


def _guard(docs: list[dict[str, Any]], count: int, prices: dict, limit_usd: float = BUDGET_GUARD_USD) -> dict[str, Any]:
    finished = [d for d in docs if done(d)]
    cost = ai_cost([project(d) for d in finished], prices)
    per_app = cost["per_application_usd"] if finished else None
    projected = None if per_app is None else per_app * count
    # 끝난 표본이 없으면 비용을 0으로 볼 수 없다. 추정 불가로 보고 제출을 멈춘다.
    if projected is None:
        reason = "inconclusive"
    else:
        reason = "over_budget" if projected > limit_usd else None
    # 단가 없는 호출은 비용 0으로 잡혀 과소 추정이 된다. 중단 사유는 아니고 기록만 한다.
    return {"sample": len(finished), "per_application_usd": per_app, "projected_usd": projected,
            "limit_usd": limit_usd, "unpriced_calls": cost["unpriced_calls"], "reason": reason}


def _write(cfg: Config, runs: dict[str, list[dict[str, Any]]], summary: dict[str, Any]) -> list[Path]:
    cfg.out_dir.mkdir(parents=True, exist_ok=True)
    docs_path, summary_path = cfg.out_dir / "docs.json", cfg.out_dir / "summary.json"
    docs_path.write_text(json.dumps({"runs": runs}, ensure_ascii=False), encoding="utf-8")
    summary_path.write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
    return [docs_path, summary_path]


def _send_replays(cfg: Config, store: Store, replay_queue: ReplayQueue) -> list[str]:
    """재생 가능 대출을 골라 재생 시작 명령을 보낸다. 모자라면 있는 만큼만 보내고 요약에 요청 수와 함께 남긴다."""
    sent = []
    for loan in store.replayable_loans(cfg.replays)[: cfg.replays]:
        if replayable(loan):
            replay_queue.send(loan)
            sent.append(loan["id"])
    return sent


def _replay_status(store: Store, ids: list[str]) -> dict[str, dict[str, Any]]:
    status = {}
    for loan in store.loans(ids) if ids else []:
        mon = loan.get("monitoring") or {}
        status[loan["id"]] = {"status": mon.get("status"), "processed_week": mon.get("processed_week")}
    return status


def run(
    cfg: Config,
    *,
    queue: Queue,
    store: Store,
    prices: dict[str, dict[str, Any]],
    replay_queue: ReplayQueue | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    if cfg.mode == "collect":
        runs = {r: [project(d) for d in store.by_run(r)] for r in cfg.run_ids}
        summary = {"run_id": cfg.run_id, "mode": "collect", "runs": {r: len(v) for r, v in runs.items()}}
        _write(cfg, runs, summary)
        return summary
    if cfg.replays and replay_queue is None:
        raise ValueError("OPS_REPLAYS에는 replay_queue가 필요하다")

    applicants = (
        [a.applicant_id for a in LOAD_GRID[: cfg.count]] if cfg.mode == "load" else list(cfg.applicants)
    )
    sent: list[dict[str, Any]] = []
    replayed: list[str] | None = None
    guard, aborted = None, False
    for i, applicant in enumerate(applicants, start=1):
        if i > 1 and cfg.interval_s:
            sleep(cfg.interval_s)
        m = message(cfg.run_id, i, applicant, clock(), cfg.source)
        queue.send(json.dumps(m, ensure_ascii=False))
        sent.append(m)
        if cfg.mode == "load" and i == GUARD_SAMPLE and len(applicants) > GUARD_SAMPLE:
            ids = {s["application_id"] for s in sent}
            sample = _wait(store, cfg.run_id, ids, clock() + timedelta(seconds=cfg.wait_s), clock, sleep)
            guard = _guard(sample, len(applicants), prices, cfg.budget_usd)
            if guard["reason"]:
                aborted = True
                break
            # 재생은 가드 통과 직후 한꺼번에 보내 남은 신청과 같은 구간에 워커를 함께 쓰게 한다.
            if cfg.replays:
                replayed = _send_replays(cfg, store, replay_queue)  # type: ignore[arg-type]
    if cfg.replays and replayed is None and not aborted:
        replayed = _send_replays(cfg, store, replay_queue)  # type: ignore[arg-type]
    ids = {s["application_id"] for s in sent}
    docs = _wait(store, cfg.run_id, ids, clock() + timedelta(seconds=cfg.wait_s), clock, sleep)
    by_id = {d["application_id"]: d for d in docs}
    unreached = [
        {"application_id": a, "status": (by_id.get(a) or {}).get("status")}
        for a in sorted(ids)
        if a not in by_id or not done(by_id[a])
    ]
    summary = {
        "run_id": cfg.run_id,
        "mode": cfg.mode,
        "submitted": len(sent),
        "reached": len(ids) - len(unreached),
        "unreached": unreached,
        "aborted": aborted,
        "guard": guard,
    }
    if cfg.replays:
        replayed = replayed or []
        summary["replays"] = {"requested": cfg.replays, "sent": replayed, "status": _replay_status(store, replayed)}
    _write(cfg, {cfg.run_id: [project(d) for d in docs]}, summary)
    return summary
