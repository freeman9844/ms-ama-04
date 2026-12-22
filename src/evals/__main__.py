"""평가 실행 진입점: python -m evals [--suite ...] [--repeats N] [--fake] [--out DIR].

리포트를 쓰면 종료 코드 0이다(suite 오류·예산 도달은 리포트의 partial·errors로 남긴다). 현행 규칙 버전에 채점 기대값이 없으면
(missing_expectations) 리포트를 쓰고 종료 코드 1이다. 대화 정리는 항상 한다.
"""

import argparse
import json
import os
import secrets
import sys
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agents.gateway import gateway_enabled
from agents.sandbox import code_runtime_from_env
from agents.txn_classify import Decider
from evals import datasets, gateway_probe, report, transport
from evals.backend import Backend, Models, azure_backend, fake_backend
from evals.judge import Judge
from evals.metering import Meter
from evals.runner import EvalRunner
from evals.suites import (
    classify,
    early_warning,
    failure,
    officer_chat,
    safety,
    underwriting,
    underwriting_extended,
)
from opsmetrics.prices import read_price_file as load_prices
from shared import otel

SUITES = ("classify", "underwriting", "early_warning", "safety")
OPT_IN = (underwriting_extended.SUITE, officer_chat.SUITE)
# 예전 suite 이름. 기존 Job 인자가 쓸 수 있어 early_warning으로 받는다.
ALIASES = {"early_warning_usd": "early_warning"}
DEFAULT_BUDGET_USD = 5.0


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def parse(argv: list[str] | None, env: Mapping[str, str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m evals")
    choices = ("all", *SUITES, *OPT_IN, *ALIASES)
    p.add_argument("--suite", choices=choices, default=env.get("EVAL_SUITE", "all"))
    p.add_argument("--repeats", type=int, help="underwriting_extended 전용 사례별 반복 수(기본 1)")
    p.add_argument("--fake", action="store_true", help="Azure 대신 가짜 HTTP 에뮬레이터로 실행")
    p.add_argument("--out", type=Path, help="결과 디렉터리(기본 eval/reports/<run_id>)")
    p.add_argument("--budget", type=float, default=float(env.get("EVAL_BUDGET_USD", DEFAULT_BUDGET_USD)))
    p.add_argument("--emit", action="store_true", default=env.get("EVAL_EMIT_LOGS") == "1",
                   help="결과 파일을 EVALCHUNK 로그 조각으로 stdout에 남긴다")
    args = p.parse_args(argv)
    if args.suite not in choices:  # argparse는 환경변수에서 온 기본값에 choices를 적용하지 않는다.
        p.error(f"알 수 없는 EVAL_SUITE: {args.suite}")
    args.suite = ALIASES.get(args.suite, args.suite)
    if args.repeats is None:
        args.repeats = 1
    elif args.suite != underwriting_extended.SUITE or args.repeats < 1:
        p.error("--repeats는 underwriting_extended에서만 양의 정수로 지정할 수 있습니다.")
    return args


def selected(suite: str) -> list[str]:
    suite = ALIASES.get(suite, suite)
    if suite == "all":
        return list(SUITES)
    # 안전성 suite는 심사 suite 결과(주입 케이스·반사실 기준선)를 쓴다.
    return ["underwriting", "safety"] if suite == "safety" else [suite]


def _missing_expectations(name: str, error: datasets.MissingExpectations) -> dict[str, Any]:
    """현행 규칙 버전의 기대값이 없을 때 모델을 부르지 않고 실패만 남기는 suite 결과."""
    f = failure("missing_expectations", name, "", str(error))
    result: dict[str, Any] = {"partial": False, "skipped": 0, "rules_version": error.version, "configs": {},
                              "cases": [], "failures": [{**f, "rules_version": error.version}], "reviewer_model": ""}
    if name == underwriting_extended.SUITE:
        result |= {"case_count": 0, "repeats": 0, "comparison": {"compared": 0, "agreed": 0, "agreement_rate": None}}
    return result


def run_suites(names: list[str], *, meter: Meter, runner: EvalRunner, models: Models, decider: Decider,
               key: bytes, log: Callable[[str], None], repeats: int = 1) -> tuple[dict[str, dict[str, Any]], list[str]]:
    results: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    missing: datasets.MissingExpectations | None = None
    uw_cases: list[datasets.UwCase] = []
    if "underwriting" in names or "safety" in names:
        try:
            uw_cases = datasets.underwriting_cases()
        except datasets.MissingExpectations as e:
            missing = e

    steps: dict[str, Callable[[], dict[str, Any]]] = {
        "classify": lambda: classify.run(
            datasets.classify_apps(), meter=meter, runner=runner, decider=decider, pseudonym_key=key, models=models),
        "underwriting": lambda: underwriting.run(
            uw_cases, [models.mini, models.full], reviewer_model=models.reviewer, meter=meter, runner=runner,
            pseudonym_key=key, judge=Judge(runner, models.judge)),
        underwriting_extended.SUITE: lambda: underwriting_extended.run(
            datasets.extended_underwriting_cases(), [models.mini, models.full], repeats=repeats,
            reviewer_model=models.reviewer, meter=meter, runner=runner, pseudonym_key=key,
            judge=Judge(runner, models.judge)),
        officer_chat.SUITE: lambda: officer_chat.run(model=models.chat, meter=meter, runner=runner),
        "early_warning": lambda: early_warning.run(
            datasets.ew_paths(), [models.mini, models.full], meter=meter, runner=runner, pseudonym_key=key),
        "safety": lambda: safety.run(
            datasets.counterfactual_cases(uw_cases), results.get("underwriting", {}).get("cases", []), models.full,
            reviewer_model=models.reviewer, meter=meter, runner=runner, pseudonym_key=key),
    }
    for name in names:
        log(f"[eval] {name} 시작 (사용 ${meter.spent_usd:.4f})")
        try:
            if missing and name in ("underwriting", "safety"):
                if name == "underwriting":
                    results[name] = _missing_expectations(name, missing)
                continue  # 안전성 suite는 심사 결과가 없으면 돌릴 수 없다
            results[name] = steps[name]()
        except datasets.MissingExpectations as e:
            results[name] = _missing_expectations(name, e)
        except Exception as e:  # noqa: BLE001 - suite 하나가 실패해도 나머지와 리포트는 남긴다
            errors.append(f"{name}: {type(e).__name__}: {str(e)[:300]}")
        log(f"[eval] {name} 끝 (사용 ${meter.spent_usd:.4f})")
    return results, errors


def _dataset(suite: str, results: dict[str, dict[str, Any]]) -> dict[str, Any]:
    if suite not in OPT_IN:
        return datasets.summary()
    if suite not in results:
        return {suite: {}}  # suite 자체가 실패했을 때 기본 평가 건수로 대신하지 않는다.
    result = results[suite]
    if suite == underwriting_extended.SUITE:
        return {"as_of": datasets.AS_OF.isoformat(), "seeds": {suite: "demo"},
                suite: {"cases": result["case_count"], "repeats": result["repeats"]}}
    questions = len(result["cases"]) + result["skipped"]
    deterministic = result["deterministic"]["attempted"]
    return {suite: {"cases": questions + deterministic, "model_questions": questions, "deterministic": deterministic}}


def run_gateway_probe(env: Mapping[str, str], *, runner: EvalRunner, meter: Meter, backend: Backend, models: Models,
                      run_id: str, out_dir: Path, emit: bool, log: Callable[[str], None]) -> int:
    """EVAL_TASK=gateway-probe: 프로브만 돌리고 probe.json을 남긴다(평가 리포트는 만들지 않음)."""
    mode = env.get("PROBE_MODE", "all")
    cleanup: dict[str, int] | None = None
    try:
        result = gateway_probe.run_probe(runner, meter, model=models.mini, mode=mode)
    finally:
        try:
            cleanup = runner.cleanup()
        except Exception as e:  # noqa: BLE001
            log(f"[probe] 대화 정리 실패: {type(e).__name__}")
        backend.close()
    result = {**result, "run_id": run_id, "gateway": runner.gateway_summary(), "cleanup": cleanup}
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / gateway_probe.OUTPUT
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"[probe] {path} " + ", ".join(f"{k}={v['reproduced']}" for k, v in result["checks"].items()))
    if emit:
        log(f"[probe] 로그 조각 {transport.emit(run_id, [path], log)}줄")
    return 0


def main(argv: list[str] | None = None, env: Mapping[str, str] = os.environ,
         log: Callable[[str], None] = print) -> int:
    args = parse(argv, env)
    if not args.fake:
        # 모델·Cosmos·큐 호출을 App Insights 의존성으로 남긴다. 연결 문자열이 없으면 아무것도 하지 않는다.
        # 짧은 Job이라도 OTel 공급자가 종료(atexit) 때 남은 텔레메트리를 내보낸다.
        otel.configure_monitor("evals", env=env, instrument_httpx=True)
    started = _now()
    run_id = env.get("CONTAINER_APP_JOB_EXECUTION_NAME") or f"local-{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    out_dir = args.out or Path("eval") / "reports" / run_id
    prices = load_prices()
    meter = Meter(prices, args.budget)
    models = Models.from_env(env)
    probe = env.get("EVAL_TASK") == gateway_probe.TASK
    # 프로브는 첫 429를 그대로 본다. 클라이언트 재시도가 기다리면 1분 토큰 창이 풀려 한도가 재현되지 않는다.
    backend = (fake_backend(meter, models, retry_throttle=not probe, analyst_code_runtime=code_runtime_from_env(env))
               if args.fake else azure_backend(meter, models, env, retry_throttle=not probe))
    runner = EvalRunner(backend.agents, meter, gateway=gateway_enabled(env) and not args.fake,
                        analyst_code_runtime=backend.analyst_code_runtime)
    if probe:
        return run_gateway_probe(env, runner=runner, meter=meter, backend=backend, models=models, run_id=run_id,
                                 out_dir=out_dir, emit=args.emit, log=log)
    # 가명 키는 실행마다 새로 만든다(평가 결과는 가명값을 저장하지 않는다).
    key = secrets.token_bytes(32)
    errors: list[str] = []
    cleanup: dict[str, int] | None = None
    try:
        results, errors = run_suites(selected(args.suite), meter=meter, runner=runner,
                                     models=models, decider=backend.decider, key=key, log=log, repeats=args.repeats)
    finally:
        try:
            cleanup = runner.cleanup()
        except Exception as e:  # noqa: BLE001
            errors.append(f"cleanup: {type(e).__name__}: {str(e)[:300]}")
        backend.close()
    summary = report.build_summary(
        run_id=run_id, mode=backend.info.get("mode", "?"), started_at=started, finished_at=_now(),
        budget_usd=args.budget, spent_usd=meter.spent_usd, dataset=_dataset(args.suite, results),
        models={"chat": models.chat} if args.suite == officer_chat.SUITE else {
            "full": models.full, "mini": models.mini, "decision": models.decision, "reviewer": models.reviewer,
            "judge": models.judge},
        prices_source=prices.get("_source", ""), suites=results, by_model=meter.by_model(), cleanup=cleanup, errors=errors,
        gateway=runner.gateway_summary(), analyst_code_runtime=backend.analyst_code_runtime,
    )
    paths = report.write(out_dir, summary, meter.records)
    log(f"[eval] 리포트 {out_dir} (partial={summary['partial']}, 실패 {sum(summary['failure_counts'].values())}건)")
    if args.emit:
        log(f"[eval] 로그 조각 {transport.emit(run_id, paths, log)}줄")
    if env.get("EVAL_BLOB_ACCOUNT_URL") and not args.fake:
        try:
            from azure.identity import ManagedIdentityCredential

            cred = ManagedIdentityCredential(client_id=env.get("AZURE_CLIENT_ID"))
            names = transport.upload(paths, account_url=env["EVAL_BLOB_ACCOUNT_URL"],
                                     container=env.get("EVAL_BLOB_CONTAINER", "eval-reports"), run_id=run_id,
                                     token=lambda: cred.get_token(transport.STORAGE_SCOPE).token)
            log(f"[eval] Blob 업로드 {len(names)}개")
        except Exception as e:  # noqa: BLE001 - 보관 사본 실패는 로그 조각으로 대신한다
            log(f"[eval] Blob 업로드 실패: {type(e).__name__}: {str(e)[:200]}")
    # 채점 기준이 없으면 점수가 없는 리포트가 성공처럼 보이지 않게 실패로 끝낸다.
    return 1 if summary["failure_counts"].get("missing_expectations") else 0


if __name__ == "__main__":
    sys.exit(main())
