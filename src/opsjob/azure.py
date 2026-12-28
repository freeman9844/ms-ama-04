"""Cosmos·Service Bus 어댑터. SDK는 지연 import(로컬 venv에 없음)."""

import json
from typing import Any

from runtime.bus import BusSender, Envelope
from shared.portfolio import portfolio_sql
from shared.product_context import product_tags

from opsjob.run import replayable

JOURNEY_QUEUE = "journey"
REPLAY_QUEUE = "monitoring-replay"
# 콘솔 재생 버튼과 같은 조건(opsjob.run.replayable). 쿼리 뒤 Python에서 한 번 더 거르고, 심사 동의가 살아 있는지도 본다.
REPLAYABLE_QUERY = (
    "SELECT * FROM c WHERE " + portfolio_sql(cents="amount_cents")
    + " AND (NOT IS_DEFINED(c.repaid_at) OR IS_NULL(c.repaid_at))"
    " AND (NOT IS_DEFINED(c.monitoring) OR IS_NULL(c.monitoring)"
    " OR (c.monitoring.status IN ('completed', 'failed', 'stopped')"
    " AND (NOT IS_DEFINED(c.monitoring.payoff_pending) OR IS_NULL(c.monitoring.payoff_pending))"
    " AND (NOT IS_DEFINED(c.monitoring.error) OR IS_NULL(c.monitoring.error)"
    " OR c.monitoring.error NOT IN ('consent_reissue_unavailable', 'monitoring_consent_ended'))))"
    " ORDER BY c.approved_at DESC"
)


class QueueSender:
    """신청 메시지를 `journey` 세션 큐로 보낸다. 세션 = 신청 번호, MessageId `start:<신청>`(재전송 중복 제거)."""

    def __init__(self, bus: BusSender) -> None:
        self._bus = bus

    def send(self, body: str) -> None:
        message = json.loads(body)
        application_id = message["application_id"]
        self._bus.send(Envelope(JOURNEY_QUEUE, message, f"start:{application_id}", application_id))


class ReplaySender:
    """콘솔 재생 버튼과 같은 재생 시작 명령. MessageId `replay:<run>:<대출>`이라 Job 재시도에도 한 번만 시작한다."""

    def __init__(self, bus: BusSender, run_id: str) -> None:
        self._bus, self._run_id = bus, run_id

    def send(self, loan: dict[str, Any]) -> None:
        body = {"loan_id": loan["id"], **product_tags(loan)}
        self._bus.send(Envelope(REPLAY_QUEUE, body, f"replay:{self._run_id}:{loan['id']}"))


class CosmosRuns:
    def __init__(self, endpoint: str, database: str, credential: Any) -> None:
        from azure.cosmos import CosmosClient

        db = CosmosClient(endpoint, credential=credential).get_database_client(database)
        self._container = db.get_container_client("applications")
        self._loans = db.get_container_client("loans")
        self._consents = db.get_container_client("consents")

    def replayable_loans(self, limit: int) -> list[dict[str, Any]]:
        """최근 승인 대출부터 훑어 심사 동의가 granted인 대출만 limit건까지 고른다(재생은 그 동의로 토큰을 다시 받는다)."""
        out: list[dict[str, Any]] = []
        for d in self._loans.query_items(REPLAYABLE_QUERY, enable_cross_partition_query=True):
            if len(out) >= limit:
                break
            if replayable(d) and self._consent_status(d.get("underwriting_consent_id")) == "granted":
                out.append(d)
        return out

    def _consent_status(self, consent_id: str | None) -> str | None:
        if not consent_id:
            return None
        try:
            return self._consents.read_item(item=consent_id, partition_key=consent_id).get("status")
        except Exception as e:  # noqa: BLE001 - SDK를 import하지 않고 404만 건너뛴다
            if getattr(e, "status_code", None) != 404:
                raise
            return None

    def loans(self, ids: list[str]) -> list[dict[str, Any]]:
        out = []
        for loan_id in ids:
            try:
                out.append(self._loans.read_item(item=loan_id, partition_key=loan_id))
            except Exception as e:  # noqa: BLE001 - SDK를 import하지 않고 404만 건너뛴다
                if getattr(e, "status_code", None) != 404:
                    raise
        return out

    def by_run(self, run_id: str) -> list[dict[str, Any]]:
        return list(
            self._container.query_items(
                "SELECT * FROM c WHERE c.run_id = @run AND "
                + portfolio_sql(cents="requested_amount_cents"),
                parameters=[{"name": "@run", "value": run_id}],
                enable_cross_partition_query=True,
            )
        )
