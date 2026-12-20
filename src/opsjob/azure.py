"""Cosmos·Service Bus 어댑터. SDK는 지연 import(로컬 venv에 없음)."""

import json
from typing import Any

from runtime.bus import BusSender, Envelope
from shared.portfolio import portfolio_sql

JOURNEY_QUEUE = "journey"


class QueueSender:
    """신청 메시지를 `journey` 세션 큐로 보낸다. 세션 = 신청 번호, MessageId `start:<신청>`(재전송 중복 제거)."""

    def __init__(self, bus: BusSender) -> None:
        self._bus = bus

    def send(self, body: str) -> None:
        message = json.loads(body)
        application_id = message["application_id"]
        self._bus.send(Envelope(JOURNEY_QUEUE, message, f"start:{application_id}", application_id))


class CosmosRuns:
    def __init__(self, endpoint: str, database: str, credential: Any) -> None:
        from azure.cosmos import CosmosClient

        db = CosmosClient(endpoint, credential=credential).get_database_client(database)
        self._container = db.get_container_client("applications")

    def by_run(self, run_id: str) -> list[dict[str, Any]]:
        return list(
            self._container.query_items(
                "SELECT * FROM c WHERE c.run_id = @run AND "
                + portfolio_sql(cents="requested_amount_cents"),
                parameters=[{"name": "@run", "value": run_id}],
                enable_cross_partition_query=True,
            )
        )
