"""`python -m opsjob` — Container Apps Job 진입점."""

import os
import sys

from evals.transport import emit
from opsjob.run import config_from_env, run
from opsmetrics.prices import load_prices
from shared import otel

# 게시 Job 작업은 Service Bus·Cosmos 없이 규칙 저장소와 해설 색인만 쓴다.
RULES_TASKS = frozenset({"rules-publish", "rules-status", "rules-manual", "rules-index"})


def main() -> int:
    task = (os.environ.get("OPS_TASK") or "").strip()
    if task in RULES_TASKS:
        from opsjob import rules

        return rules.main_rules(os.environ)
    if task == "egress-probe":
        from opsjob import egress

        return egress.main_egress(os.environ)
    if task:
        print(f"unknown OPS_TASK: {task}", file=sys.stderr)
        return 1

    from azure.identity import ManagedIdentityCredential

    from opsjob.azure import CosmosRuns, QueueSender, ReplaySender
    from runtime.bus import ServiceBusSender

    # Cosmos·Service Bus 호출을 App Insights 의존성으로 남긴다. 남은 텔레메트리는 종료(atexit) 때 내보낸다.
    otel.configure_monitor("opsjob")
    cfg = config_from_env(os.environ)
    credential = ManagedIdentityCredential(client_id=os.environ.get("AZURE_CLIENT_ID"))
    bus = ServiceBusSender(os.environ["SERVICEBUS_FQDN"], credential)
    try:
        summary = run(
            cfg,
            queue=QueueSender(bus),
            store=CosmosRuns(os.environ["COSMOS_ENDPOINT"], os.environ["COSMOS_DATABASE"], credential),
            prices=load_prices(),
            replay_queue=ReplaySender(bus, cfg.run_id),
        )
    finally:
        bus.close()
    emit(cfg.run_id, [cfg.out_dir / "docs.json", cfg.out_dir / "summary.json"], print)
    return 0 if summary.get("mode") == "collect" or summary.get("submitted") else 1


if __name__ == "__main__":
    sys.exit(main())
