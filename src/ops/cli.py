"""운영 CLI: python -m ops <명령>."""
from __future__ import annotations

import argparse
import json
import sys
from typing import Callable

from agents.sandbox import CODE_RUNTIMES
from ops import console_access
from ops import deploy as deploy_module
from ops import egress, faults, model_compare, opsrun, overload, sandbox_probe, sre_agent, worker_rbac
from ops import rules as rules_module
from ops.costs import FX_FLAG
from ops.azcli import OpsError, Runner, subprocess_runner
from ops.azdenv import get_env
from ops.console_gate import check_console_gate
from ops.eval_runner import run_eval, run_gateway_probe
from ops.lifecycle import pause, resume, teardown
from ops.smoke_runner import run_smoke
from ops.window import close_window, fetch_public_ip, open_window, window_status

EVAL_SUITES = ("all", "classify", "underwriting", "early_warning", "safety")
MAX_EVAL_BUDGET_USD = 15.0
GATEWAY_PROBE_MODES = ("all", "throttle", "unsafe")


def eval_overrides(suite: str, full: str | None, mini: str | None, budget: float | None,
                   code_runtime: str | None = None) -> dict[str, str] | None:
    """모델·예산·분석가 계산 도구를 지정하면 평가 Job 환경 변수 덮어쓰기를 만든다. 아무것도 없으면 None(run_eval이 suite만 처리)."""
    if budget is not None and not 0 < budget <= MAX_EVAL_BUDGET_USD:
        raise OpsError(f"--budget은 0 초과 {MAX_EVAL_BUDGET_USD:g} 이하입니다(USD)")
    if full is None and mini is None and budget is None and code_runtime is None:
        return None
    overrides = {} if suite == "all" else {"EVAL_SUITE": suite}
    pairs = (("EVAL_FULL_MODEL", full), ("EVAL_MINI_MODEL", mini), ("ANALYST_CODE_RUNTIME", code_runtime))
    for key, value in pairs:
        if value is not None:
            overrides[key] = value
    if budget is not None:
        overrides["EVAL_BUDGET_USD"] = f"{budget:g}"
    return overrides


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m ops", description="데모 환경 운영 도구")
    commands = parser.add_subparsers(dest="command", required=True)

    window = commands.add_parser("window", help="배포 창(운영자 IP 한정 public access)")
    actions = window.add_subparsers(dest="action", required=True)
    opener = actions.add_parser("open", help="배포 창 열기")
    opener.add_argument("--ip", help="허용할 공인 IPv4(기본: 자동 감지)")
    opener.add_argument("--acr", action="store_true", help="az acr build를 위해 ACR도 전체 공개")
    opener.add_argument("--provision", action="store_true", help="빠른 경로 대신 전체 프로비저닝")
    closer = actions.add_parser("close", help="배포 창 닫기")
    closer.add_argument("--provision", action="store_true", help="빠른 경로 대신 전체 프로비저닝")
    actions.add_parser("status", help="배포 창 상태와 IP 변경 확인")

    waf = commands.add_parser("waf", help="콘솔 App Gateway WAF")
    waf_actions = waf.add_subparsers(dest="action", required=True)
    ip_filter = waf_actions.add_parser("ip-filter", help="운영자 IP 규칙 끄기(데모 비밀번호로 대신)·켜기·상태")
    ip_filter.add_argument("mode", choices=("off", "on", "status"))
    ip_filter.add_argument("--ip", help="on: 허용할 공인 IPv4(기본: 자동 감지)")

    pauser = commands.add_parser("pause", help="SERVICEBUS_DRAINING으로 콘솔 쓰기를 막고 큐·outbox(VNet 안 job-wake 확인)를 "
                                              "비운 뒤 SERVICEBUS_FENCED로 job-wake 버스를 끄고 큐를 다시 확인해 "
                                              "Service Bus Premium 삭제(비용 절감)")
    pauser.add_argument("--discard-dlq", action="store_true",
                        help="DLQ에 메시지가 있어도 삭제(기본은 DLQ 수를 보여 주고 거부)")
    commands.add_parser("resume", help="Service Bus 다시 배포")
    commands.add_parser("smoke", help="VNet 안 smoke Job 실행 + (멈춘 App Gateway 시작) + 콘솔 로그인 관문 확인")
    evaluator = commands.add_parser("eval", help="평가 Job 실행 후 리포트를 eval/reports/<실행>/에 저장")
    evaluator.add_argument("--suite", default="all", choices=EVAL_SUITES)
    evaluator.add_argument("--collect", metavar="EXECUTION", help="Job을 다시 돌리지 않고 끝난 실행의 리포트만 회수")
    evaluator.add_argument("--full-model", metavar="DEPLOYMENT", help="full 구성 모델(EVAL_FULL_MODEL) 덮어쓰기")
    evaluator.add_argument("--mini-model", metavar="DEPLOYMENT", help="mini 구성 모델(EVAL_MINI_MODEL) 덮어쓰기")
    evaluator.add_argument("--budget", type=float,
                           help=f"평가 비용 한도(USD, EVAL_BUDGET_USD, 최대 {MAX_EVAL_BUDGET_USD:g})")
    evaluator.add_argument("--code-runtime", choices=CODE_RUNTIMES,
                           help="분석가 계산 도구(ANALYST_CODE_RUNTIME) 덮어쓰기. sandbox 전환 비교용")
    eval_actions = evaluator.add_subparsers(dest="eval_action")
    comparer = eval_actions.add_parser("compare", help="평가 실행들을 기준선과 비교해 분석 모델 후보 판정")
    comparer.add_argument("executions", nargs="+", metavar="EXECUTION", help="eval/reports/<실행>/summary.json")
    gateway = commands.add_parser("gateway", help="AI 게이트웨이(APIM) 확인")
    gateway_actions = gateway.add_subparsers(dest="action", required=True)
    probe = gateway_actions.add_parser("probe", help="eval Job으로 토큰 한도(429)·콘텐츠 차단(403) 재현")
    probe.add_argument("--mode", default="all", choices=GATEWAY_PROBE_MODES)
    probe.add_argument("--collect", metavar="EXECUTION", help="Job을 다시 돌리지 않고 끝난 프로브 결과만 회수")
    sandbox = commands.add_parser("sandbox", help="분석가 Sandbox 확인")
    sandbox_actions = sandbox.add_subparsers(dest="action", required=True)
    sandbox_actions.add_parser("probe", help="R19 격리 프로브: egress Deny sandbox에서 인터넷·VNet 사설 IP·IMDS 차단 확인 "
                                        "(대조군 Allow sandbox 포함, 결과는 ops/reports/sandbox-probe-<UTC>/)")
    egress_cmd = commands.add_parser("egress", help="송신 통제(Azure Firewall, ADR-016) 확인")
    egress_actions = egress_cmd.add_subparsers(dest="action", required=True)
    egress_actions.add_parser("probe", help="job-ops에서 허용·비허용 목적지를 두드리고 방화벽 로그와 대조 "
                                            "(audit·enforced, 결과는 ops/reports/egress-probe-<UTC>/)")
    egress_review = egress_actions.add_parser("review", help="catch-all에 걸렸거나 거부된 흐름을 서브넷·목적지별로 집계 "
                                                             "(허용 목록 보강 근거, ops/reports/egress-review-<UTC>/)")
    egress_review.add_argument("--hours", type=int, default=24, help="조회 기간(시간, 1~720)")
    loader = commands.add_parser("load", help="job-ops로 균형 격자 신청을 제출하고 결과를 ops/reports/<run>/에 저장")
    loader.add_argument("--count", type=int, default=opsrun.MAX_COUNT, help=f"제출 건수(1~{opsrun.MAX_COUNT})")
    loader.add_argument("--interval", type=float, default=15.0, help="제출 간격 초")
    loader.add_argument("--budget", type=float, help=f"비용 가드 한도(USD, 기본 8, 최대 {opsrun.MAX_BUDGET_USD:g})")
    loader.add_argument("--replays", type=int, default=0,
                        help=f"사후 재생을 섞을 대출 수(0~{opsrun.MAX_REPLAYS}, job-ops가 재생 가능 대출을 고름)")
    meter = commands.add_parser("metrics", help="SLO·비용·공정성 보고서(ops/reports/<run>/report.md)")
    meter.add_argument("--run", required=True, help="ops load가 출력한 run ID")
    meter.add_argument("--fault-runs", nargs="*", default=[], help="ops fault run이 출력한 run ID")
    meter.add_argument("--fixed-monthly-usd", type=float, help="고정비(월, USD) 수동 입력")
    meter.add_argument(FX_FLAG, type=float, help="비용 통화가 원화일 때 환율")
    meter.add_argument("--recollect", action="store_true", help="job-ops로 신청 상태를 다시 수집")
    fault = commands.add_parser("fault", help="장애 주입(리비전 갱신)")
    fault_actions = fault.add_subparsers(dest="action", required=True)
    fault_actions.add_parser("source", help="Mock 데이터 원천 일시 오류").add_argument("mode", choices=("flaky", "off"))
    fault_actions.add_parser("policy", help="Policy 서비스 503").add_argument("mode", choices=("on", "off"))
    fault_actions.add_parser("status", help="현재 장애 모드")
    fault_actions.add_parser("run", help="토글 → 제출 → 대기 → 원복").add_argument(
        "scenario", choices=(*faults.SCENARIOS, overload.OVERLOAD.name))
    fault_actions.add_parser("tpm", help=f"{overload.ANALYST_PRODUCT} 토큰 한도(TPM) 조회·설정").add_argument(
        "value", nargs="?", type=int, help="설정할 TPM(없으면 현재 값 출력)")
    deployer = commands.add_parser("deploy", help="정책·Mock·콘솔·평가·runtime 이미지(ACR Build) 배포")
    deployer.add_argument("target", nargs="?", default="all", choices=deploy_module.TARGETS)
    deployer.add_argument("--provision", action="store_true",
                          help="이미지만 바꾸지 않고 전체 프로비저닝(Bicep 변경을 함께 반영할 때)")
    rules = commands.add_parser("rules", help="판정 규칙셋·해설 게시·상태(Blob WORM + App Configuration + AI Search)")
    rules_actions = rules.add_subparsers(dest="action", required=True)
    rules_publish = rules_actions.add_parser("publish", help="이미지에 동봉된 규칙셋을 게시(job-rules)")
    rules_publish.add_argument("version", help="게시할 규칙 버전(예: usd-v2)")
    rules_publish.add_argument("--current", metavar="PRODUCT_VERSION",
                               help="이 상품 버전의 현행 규칙 포인터도 게시한 버전으로 옮김")
    for action, text in (("manual", "규정 해설만 게시하고 색인(job-rules)"),
                         ("index", "WORM Blob에서 규정 해설을 다시 색인(job-rules)")):
        rules_actions.add_parser(action, help=text).add_argument("version", help="규칙 버전(예: usd-v2)")
    rules_actions.add_parser("status", help="포인터·카탈로그·블롭·보존 정책·해시 불일치 조회(job-rules)")
    destroy = commands.add_parser("teardown", help="환경 전체 삭제")
    destroy.add_argument("--confirm", required=True, help="삭제할 리소스 그룹 이름")
    sre = commands.add_parser("sre", help="Azure SRE Agent(rg-<env>-sre) 만들기·점검·삭제. 있는 동안 상시 과금")
    sre_actions = sre.add_subparsers(dest="action", required=True)
    sre_actions.add_parser("up", help="infra/sre-agent Bicep 배포 + 인시던트 대응·예약 작업 적용")
    sre_actions.add_parser("check", help="에이전트·커넥터·역할·자동화 점검")
    sre_down = sre_actions.add_parser("down", help="대상 그룹 역할 할당 제거 후 rg-<env>-sre 삭제(과금 중지)")
    sre_down.add_argument("--confirm", required=True, help="삭제할 SRE 리소스 그룹 이름(rg-<env>-sre)")
    rbac = commands.add_parser("rbac", help="데이터 평면 역할 할당 점검·정리")
    rbac_targets = rbac.add_subparsers(dest="target", required=True)
    workers = rbac_targets.add_parser("workers", help="워커 할당을 infra/worker-data-grants.json과 비교")
    workers_actions = workers.add_subparsers(dest="action", required=True)
    workers_actions.add_parser("status", help="없는 할당과 남는 할당 조회(차이가 있으면 종료 코드 2)")
    workers_prune = workers_actions.add_parser("prune", help="남는 할당 목록(기본 dry-run)")
    workers_prune.add_argument("--apply", action="store_true", help="목록의 할당을 실제로 삭제(missing이 있으면 거부)")
    workers_prune.add_argument("--force", action="store_true",
                               help="missing이 있어도 삭제(워커가 403이 될 수 있음. 정상 배포 절차에서는 쓰지 않음)")
    return parser


def main(argv: list[str] | None = None, *, runner: Runner = subprocess_runner,
         public_ip: Callable[[], str] = fetch_public_ip, out=None) -> int:
    out = out or sys.stdout
    args = build_parser().parse_args(argv)
    try:
        if args.command == "window" and args.action == "open":
            ip = open_window(runner, args.ip or public_ip(), acr=args.acr, full_provision=args.provision)
            suffix = " (ACR 전체 공개)" if args.acr else ""
            print(f"배포 창을 열었습니다: {ip}{suffix}. 작업 후 `python -m ops window close`로 닫으세요.", file=out)
        elif args.command == "window" and args.action == "close":
            close_window(runner, full_provision=args.provision)
            print("배포 창을 닫았습니다.", file=out)
        elif args.command == "window":
            try:
                current = public_ip()
            except (OpsError, OSError):
                current = None
            status = window_status(runner, current)
            if status.closing:
                state = "닫는 중(close 미완료)"
            else:
                state = f"열림({status.allowed_ip})" if status.open else "닫힘"
            print(f"배포 창: {state}, ACR 공개: {status.acr_public}, 현재 공인 IP: {current or '확인 불가'}", file=out)
            if status.warning:
                print(f"경고: {status.warning}", file=out)
                return 2
        elif args.command == "waf" and args.mode == "off":
            password = console_access.ip_filter_off(runner)
            print("콘솔 WAF 운영자 IP 규칙을 껐습니다(관리 규칙은 유지). 어디서든 접속되지만 데모 비밀번호가 필요합니다.",
                  file=out)
            print(f"데모 로그인: demo.officer / {password}  (다시 보기: azd env get-value CONSOLE_DEMO_PASSWORD)",
                  file=out)
            print("테스트가 끝나면 `python -m ops waf ip-filter on`으로 다시 켜세요.", file=out)
        elif args.command == "waf" and args.mode == "on":
            ip = console_access.ip_filter_on(runner, args.ip or public_ip())
            print(f"콘솔 WAF 운영자 IP 규칙을 켰습니다: {ip}만 허용.", file=out)
        elif args.command == "waf":
            status = console_access.ip_filter_status(runner)
            print(f"WAF 운영자 IP 규칙: {status.state}, 허용: {', '.join(status.allowed) or '-'}, "
                  f"데모 비밀번호: {'설정됨' if status.password_set else '없음'}", file=out)
        elif args.command == "pause":
            deleted = pause(runner, discard_dlq=args.discard_dlq)
            print("Service Bus를 삭제했습니다." if deleted else "Service Bus가 이미 없습니다.", file=out)
        elif args.command == "resume":
            resume(runner)
            print("Service Bus를 다시 배포했습니다.", file=out)
        elif args.command == "deploy":
            deployed = deploy_module.deploy(runner, args.target, root=deploy_module.ROOT,
                                            full_provision=args.provision)
            print("배포했습니다: " + ", ".join(deployed), file=out)
        elif args.command == "smoke":
            # 경로만 붙고 방화벽이 없으면 Job의 송신이 끊기므로, 운영자 PC에서 ARM으로 먼저 점검한다.
            env = get_env(runner)
            firewall = egress.check_egress_firewall(runner, env)
            print(f"방화벽 확인: {firewall or f'사용 안 함({egress.active_mode(env)})'}", file=out)
            print(f"smoke 성공: {run_smoke(runner)}", file=out)
            if console_access.ensure_gateway_running(runner):
                print("App Gateway가 멈춰 있어 다시 시작했습니다.", file=out)
            print(f"콘솔 관문 확인: {check_console_gate(env)}", file=out)
        elif args.command == "eval" and args.eval_action == "compare":
            selected, report = model_compare.compare_runs(args.executions)
            choice = f"{selected.model} ({selected.execution}, {selected.slot})" if selected else "교체 없음"
            print(f"선택: {choice}", file=out)
            print(f"비교 리포트: {report}", file=out)
        elif args.command == "eval":
            overrides = eval_overrides(args.suite, args.full_model, args.mini_model, args.budget, args.code_runtime)
            result = run_eval(runner, suite=args.suite, collect=args.collect, overrides=overrides)
            summary = result.summary
            failures = sum(summary.get("failure_counts", {}).values())
            print(f"평가 완료: {result.execution} (partial={summary.get('partial')}, "
                  f"사용 ${summary.get('spent_usd')}, 실패 {failures}건)", file=out)
            print(f"리포트: {result.out_dir}", file=out)
        elif args.command == "gateway":
            result = run_gateway_probe(runner, mode=args.mode, collect=args.collect)
            print(json.dumps(result.summary, ensure_ascii=False, indent=2), file=out)
            print(f"프로브 결과: {result.out_dir}", file=out)
            checks = result.summary.get("checks")
            checks = checks if isinstance(checks, dict) else {}
            # 빈 checks는 all()이 True가 되므로 재현 실패로 따로 막는다.
            if not checks or not all(isinstance(c, dict) and c.get("reproduced") for c in checks.values()):
                return 2
        elif args.command == "sandbox":
            result = sandbox_probe.run_probe(runner)
            print(json.dumps(result.result["verdict"], ensure_ascii=False, indent=2), file=out)
            print(f"프로브 결과: {result.out_dir}", file=out)
            if not result.result["verdict"]["passed"]:
                return 2
        elif args.command == "egress" and args.action == "probe":
            result = egress.run_probe(runner, progress=lambda m: print(m, file=out))
            print(json.dumps(result.result["verdict"], ensure_ascii=False, indent=2), file=out)
            print(f"프로브 결과: {result.out_dir}", file=out)
            if not result.result["verdict"]["passed"]:
                return 2
        elif args.command == "egress":
            result = egress.review(runner, hours=args.hours)
            body = result.result
            print(f"최근 {body['hours']}시간 catch-all·거부 흐름 {body['total']}건", file=out)
            for row in body["rows"][:20]:
                print(f"  {row['subnet']:<14} {row['destination']}:{row['port']} {row['action']} x{row['count']}",
                      file=out)
            print(f"검토 결과: {result.out_dir}", file=out)
        elif args.command == "load":
            result = opsrun.load(runner, count=args.count, interval_s=args.interval, budget_usd=args.budget,
                                 replays=args.replays, progress=lambda m: print(m, file=out))
            s = result.summary
            print(f"제출 {s['submitted']}건, 도달 {s['reached']}건, 미도달 {len(s['unreached'])}건 "
                  f"(run {result.run_id})", file=out)
            if s.get("replays"):
                print(f"사후 재생 요청 {s['replays']['requested']}건, 발송 {len(s['replays']['sent'])}건", file=out)
            if s.get("aborted"):
                projected = s["guard"].get("projected_usd")
                if projected is None:
                    print("예산 가드로 제출 중단: 표본 신청이 끝나지 않아 비용을 추정할 수 없습니다", file=out)
                else:
                    print(f"예산 가드로 제출 중단: 예상 ${projected:.2f}", file=out)
            print(f"다음: python -m ops metrics --run {result.run_id}", file=out)
        elif args.command == "metrics":
            path = opsrun.metrics(runner, args.run, fault_runs=args.fault_runs,
                                  fixed_monthly_usd=args.fixed_monthly_usd, fx_krw_per_usd=args.fx_krw_per_usd,
                                  recollect=args.recollect)
            print(f"보고서: {path / 'report.md'}", file=out)
        elif args.command == "fault" and args.action == "status":
            for target, mode in faults.status(runner).items():
                print(f"{target}: {mode}", file=out)
            print(f"analyst-tpm: {overload.get_tpm(runner)}", file=out)
        elif args.command == "fault" and args.action == "tpm":
            if args.value is None:
                print(f"{overload.ANALYST_PRODUCT} TPM: {overload.get_tpm(runner)}", file=out)
            else:
                if args.value <= 0:
                    raise OpsError("TPM은 0보다 커야 합니다")
                previous = overload.set_tpm(runner, args.value)
                print(f"{overload.ANALYST_PRODUCT} TPM: {previous} → {args.value}", file=out)
        elif args.command == "fault" and args.action == "run" and args.scenario == overload.OVERLOAD.name:
            result = overload.run_overload(runner, progress=lambda m: print(m, file=out))
            print(f"{args.scenario} 완료, 원복 확인: run {result.run_id} "
                  f"(도달 {result.summary['reached']}/{result.summary['submitted']})", file=out)
        elif args.command == "fault" and args.action == "run":
            result = faults.run_scenario(runner, args.scenario, progress=lambda m: print(m, file=out))
            print(f"{args.scenario} 완료, 원복 확인: run {result.run_id} "
                  f"(도달 {result.summary['reached']}/{result.summary['submitted']})", file=out)
        elif args.command == "fault":
            faults.set_fault(runner, args.action, args.mode in ("flaky", "on"))
            print(f"{args.action} 장애 모드: {args.mode}", file=out)
        elif args.command == "rules":
            progress = lambda m: print(m, file=sys.stderr)  # noqa: E731 - 결과 JSON만 stdout에 둔다.
            if args.action == "publish":
                result = rules_module.publish(runner, args.version, args.current, progress=progress)
            elif args.action == "manual":
                result = rules_module.manual(runner, args.version, progress=progress)
            elif args.action == "index":
                result = rules_module.index(runner, args.version, progress=progress)
            else:
                result = rules_module.status(runner, progress=progress)
            print(json.dumps(result, ensure_ascii=False, indent=2), file=out)
        elif args.command == "teardown":
            teardown(runner, args.confirm)
            print(f"{args.confirm} 삭제를 마쳤습니다.", file=out)
        elif args.command == "sre" and args.action == "up":
            result = sre_agent.up(runner)
            print(f"SRE Agent를 만들었습니다: {result.get('SRE_AGENT_NAME')} ({result.get('SRE_AGENT_RESOURCE_GROUP')})",
                  file=out)
            print("적용: " + ", ".join(result["applied"]), file=out)
            print(f"포털: {result.get('SRE_AGENT_PORTAL_URL')}", file=out)
            print("상시 비용 시간당 $0.40이 나갑니다. 점검 후 `python -m ops sre down --confirm "
                  f"{result.get('SRE_AGENT_RESOURCE_GROUP')}`로 지우세요.", file=out)
        elif args.command == "sre" and args.action == "check":
            checks = sre_agent.check(runner)
            for item in checks:
                print(f"[{'OK' if item.ok else 'FAIL'}] {item.name}: {item.detail}", file=out)
            if not all(item.ok for item in checks):
                return 2
        elif args.command == "sre":
            removed = sre_agent.down(runner, args.confirm)
            print(f"역할 할당 {len(removed)}개를 지우고 {args.confirm}를 삭제했습니다.", file=out)
        elif args.command == "rbac" and args.action == "status":
            return worker_rbac.run_status(runner, out)
        elif args.command == "rbac":
            return worker_rbac.run_prune(runner, out, apply=args.apply, force=args.force)
    except OpsError as err:
        print(f"오류: {err}", file=sys.stderr)
        return 1
    return 0
