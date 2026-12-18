"""동의 명령 inbox(Cosmos `consent_commands`, 파티션 키 /consent_id). 콘솔·워커 공용 형식(스펙 5.5b).

명령은 먼저 inbox 문서로 남기고, Service Bus가 켜져 있으면 같은 MessageId로 `consent` 큐에도 보낸다.
꺼져 있으면 job-wake가 inbox에서 집어 처리한다. 처리한 문서는 `processed_at`을 채운다.
"""

from datetime import datetime
from typing import Any
from uuid import uuid4

from runtime.bus import Envelope

INBOX_CONTAINER = "consent_commands"
CONSENT_QUEUE = "consent"


def inbox_doc(cmd: dict[str, Any], now: datetime) -> dict[str, Any]:
    return {
        "id": str(uuid4()),
        "consent_id": cmd["consent_id"],
        "command": cmd,
        "received_at": now.isoformat(),
        "processed_at": None,
    }


def envelope_for(doc: dict[str, Any]) -> Envelope:
    """inbox 문서의 `consent` 큐 메시지. 세션 ID는 동의 ID라 한 동의의 명령은 차례로 처리된다."""
    return Envelope(
        queue=CONSENT_QUEUE,
        body=doc["command"],
        message_id=f"consent-cmd:{doc['id']}",
        session_id=doc["consent_id"],
    )
