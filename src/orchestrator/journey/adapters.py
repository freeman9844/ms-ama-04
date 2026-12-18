"""Azure·HTTP 어댑터와 앱 설정에서 Deps 조립. Azure SDK는 지연 import한다."""

import hashlib
import json
import os
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from agents.data_assembly import SourceError
from agents.gateway import GatewayRunner, decision_base, gateway_enabled
from agents.pretranslate import _OWNER_KEY
from agents.runtime import FoundryAgents
from agents.sandbox import SANDBOX_SCOPE, RestSandboxGroupClient, SandboxRunner, endpoint_for_region
from agents.translator import TRANSLATE_MODEL, Translator
from agents.txn_classify import DecisionClient
from agents.underwriting_specs import CODE_RUNTIMES
from journey import telemetry
from journey.activities import (
    ANALYST_MODEL,
    CLASSIFIER_MODEL,
    COLLECTIONS_MODEL,
    ENDED_CONSENT,
    EW_MODEL,
    NOTICE_MODEL,
    REVIEWER_MODEL,
    Deps,
    DocumentStore,
    StoreCache,
)
from journey.circuit import CircuitBreaker
from journey.models import KST
from journey.publishing import PublishingStore
from runtime.bus import BusSender, Envelope, ServiceBusSender, is_bus_enabled
from shared.consent_inbox import INBOX_CONTAINER
from shared.contracts import UsdPolicyDecision, UsdProduct

FOUNDRY_SCOPE = "https://ai.azure.com/.default"
COGNITIVE_SCOPE = "https://cognitiveservices.azure.com/.default"
PSEUDONYM_SECRET = "pseudonym-key"
# 인라인 재생 한 주차의 최소 시간(초). 콘솔이 주차가 하나씩 쌓이는 모습을 보도록 한다. REPLAY_WEEK_SECONDS로 바꾼다.
REPLAY_WEEK_SECONDS = 3.0
_ENDED_SQL = ", ".join(f"'{s}'" for s in ENDED_CONSENT)
SOURCE_PATHS = {
    "profile": "/mydata/profile",
    "transactions": "/mydata/transactions",
    "tax": "/tax/filings",
    "pg": "/pg/settlements",
    "marketplace": "/marketplace/store",
    "flow": "/mydata/flow",
    "pg_flow": "/pg/flow",
    "market_flow": "/marketplace/flow",
}


def _http(base_url: str, client: httpx.Client | None, timeout: float) -> httpx.Client:
    return client or httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout)


# 문서의 ISO 시각은 오프셋이 제각각이다(KST·UTC). Cosmos 문자열 비교로는 정확히 거를 수 없어,
# 가장 큰 오프셋(+14시간)만큼 넓힌 경계로 후보를 고른 뒤 실제 시각으로 다시 거른다.
_OFFSET_SLACK = timedelta(hours=14, minutes=1)


def _parse_at(value: Any) -> datetime:
    at = datetime.fromisoformat(value)
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)


def _string_bound(iso: str) -> str:
    return (_parse_at(iso).astimezone(UTC) + _OFFSET_SLACK).strftime("%Y-%m-%dT%H:%M:%S")


def _at_or_before(value: Any, limit: datetime, *, invalid: bool) -> bool:
    try:
        return _parse_at(value) <= limit
    except (TypeError, ValueError):
        return invalid


def _ids_at_or_before(rows: list[dict[str, Any]], iso: str, *, invalid: bool) -> list[str]:
    limit = _parse_at(iso)
    return [r["id"] for r in rows if _at_or_before(r.get("at"), limit, invalid=invalid)]


class HttpMockApi:
    def __init__(self, base_url: str = "", *, client: httpx.Client | None = None, timeout: float = 30.0) -> None:
        self._client = _http(base_url, client, timeout)

    def create_consent(self, applicant_id: str, scopes: list[str], purpose: str, ttl_days: int,
                       *, product: UsdProduct | None = None) -> dict[str, Any]:
        r = self._client.post(
            "/consents",
            json={"applicant_id": applicant_id, "scopes": scopes, "purpose": purpose, "ttl_days": ttl_days,
                  **(product.model_dump() if product else {})},
        )
        r.raise_for_status()
        return r.json()

    def reissue_token(self, consent_id: str, scopes: list[str]) -> dict[str, Any]:
        try:
            r = self._client.post(f"/consents/{consent_id}/token", json={"scopes": scopes})
        except httpx.HTTPError as e:
            raise SourceError(None, type(e).__name__) from e
        if r.status_code >= 400:
            raise SourceError(r.status_code, r.text[:200])
        return r.json()

    def revoke(self, consent_id: str) -> str:
        """The API acknowledges a well-formed revoke only after persisting its tombstone."""
        r = self._client.post(f"/consents/{consent_id}/revoke")
        if r.status_code == 404:
            return "absent"
        r.raise_for_status()
        return "revoked" if r.status_code == 204 else "unacknowledged"

    def fetch(self, source: str, token: str, params: Mapping[str, str | int] | None = None) -> Any:
        try:
            r = self._client.get(
                SOURCE_PATHS[source],
                headers={"Authorization": f"Bearer {token}"},
                params=dict(params) if params else None,
            )
        except httpx.HTTPError as e:
            raise SourceError(None, type(e).__name__) from e
        if r.status_code >= 400:
            raise SourceError(r.status_code, r.text[:200])
        return r.json()


class PolicyUnavailable(RuntimeError):
    pass


class HttpPolicyApi:
    def __init__(
        self,
        base_url: str = "",
        *,
        client: httpx.Client | None = None,
        timeout: float = 30.0,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        self._client = _http(base_url, client, timeout)
        self._breaker = breaker

    def decide(self, features: dict[str, Any]) -> dict[str, Any]:
        b = self._breaker
        if b is not None and not b.allow():
            raise PolicyUnavailable("circuit_open")
        try:
            r = self._client.post("/v1/decisions", json=features)
        except Exception as e:
            # httpx 밖의 예외도 실패로 기록한다. 아니면 half_open 시험이 끝나지 않아 서킷이 영영 막힌다.
            if b is not None:
                b.failure()
            raise PolicyUnavailable(type(e).__name__) from e
        if b is not None:
            b.failure() if r.status_code >= 500 else b.success()
        if r.status_code != 200:
            raise PolicyUnavailable(f"HTTP {r.status_code} {r.text[:200]}")
        return UsdPolicyDecision.model_validate(r.json()).model_dump(mode="json")


class CosmosStore:
    def __init__(self, endpoint: str, database: str, credential: Any) -> None:
        from azure.cosmos import CosmosClient

        self._db = CosmosClient(endpoint, credential=credential).get_database_client(database)

    def create_if_absent(self, container: str, document: dict[str, Any]) -> None:
        from azure.cosmos.exceptions import CosmosResourceExistsError

        try:
            self._db.get_container_client(container).create_item(document)
        except CosmosResourceExistsError:
            pass

    def upsert(self, container: str, document: dict[str, Any]) -> None:
        self._db.get_container_client(container).upsert_item(document)

    def pending_raw_repairs(self) -> list[str]:
        return list(self._db.get_container_client("consents").query_items(
            "SELECT VALUE c.id FROM c WHERE IS_OBJECT(c.purpose_end_pending) OR "
            "c.foundry_repair_pending = true OR c.deletion_notice_pending = true OR c.raw_repair_pending = true OR "
            f"(c.raw_write_count > 0 AND c.status IN ({_ENDED_SQL})) OR "
            f"(c.deletion_complete = false AND c.status IN ({_ENDED_SQL}))",
            enable_cross_partition_query=True))

    # ---- job-wake 질의(스펙 5.3·5.5b) ----

    def due_journeys(self, now_iso: str) -> list[str]:
        """run.wake_at이 지난 진행 중 신청."""
        rows = self._query(
            "applications",
            "SELECT c.id, c.run.wake_at AS at FROM c WHERE c.run.phase != 'done' AND IS_STRING(c.run.wake_at) "
            "AND c.run.wake_at <= @bound", now_iso)
        return _ids_at_or_before(rows, now_iso, invalid=False)

    def stale_runnings(self, before_iso: str) -> list[str]:
        """실행 중 표시(run.running.started_at)가 before_iso 이전인 진행 중 신청. 시각을 읽을 수 없으면 낡은 것으로 본다."""
        rows = self._query(
            "applications",
            "SELECT c.id, c.run.running.started_at AS at FROM c WHERE c.run.phase != 'done' "
            "AND IS_OBJECT(c.run.running) AND (NOT IS_STRING(c.run.running.started_at) "
            "OR c.run.running.started_at <= @bound)", before_iso)
        return _ids_at_or_before(rows, before_iso, invalid=True)

    def pending_outboxes(self, before_iso: str) -> list[tuple[str, str]]:
        """outbox가 남은 채 before_iso 뒤로 바뀌지 않은 문서(컨테이너, ID). 지금은 신청 문서만 outbox를 쓴다."""
        ts = int(datetime.fromisoformat(before_iso).timestamp())
        ids = self._db.get_container_client("applications").query_items(
            "SELECT VALUE c.id FROM c WHERE ARRAY_LENGTH(c.run.outbox) > 0 AND c._ts <= @ts",
            parameters=[{"name": "@ts", "value": ts}], enable_cross_partition_query=True)
        return [("applications", i) for i in ids]

    def due_consents(self, now_iso: str) -> list[str]:
        """lifecycle.wake_at이 지난 대기·삭제 중 동의. 삭제 중은 처리자가 멈췄을 때의 30분 재시도다."""
        rows = self._query(
            "consents",
            "SELECT c.id, c.lifecycle.wake_at AS at FROM c WHERE c.lifecycle.state IN ('waiting', 'deleting') "
            "AND IS_STRING(c.lifecycle.wake_at) AND c.lifecycle.wake_at <= @bound", now_iso)
        return _ids_at_or_before(rows, now_iso, invalid=False)

    def pending_inbox(self, before_iso: str | None) -> list[dict[str, Any]]:
        """처리되지 않은 동의 명령 inbox 문서. before_iso가 있으면 그 전에 받은 것만."""
        unprocessed = "(NOT IS_DEFINED(c.processed_at) OR IS_NULL(c.processed_at))"
        if before_iso is None:
            return list(self._db.get_container_client(INBOX_CONTAINER).query_items(
                f"SELECT * FROM c WHERE {unprocessed}", enable_cross_partition_query=True))
        docs = self._query(INBOX_CONTAINER,
                           f"SELECT * FROM c WHERE {unprocessed} AND c.received_at <= @bound", before_iso)
        limit = _parse_at(before_iso)
        return [d for d in docs if _at_or_before(d.get("received_at"), limit, invalid=True)]

    def recent_changes(self, container: str, since_ts: int, until_ts: int) -> list[dict[str, Any]]:
        """_ts(초)가 since_ts 이상 until_ts 이하인 문서의 {id, pk, _etag}만. 번역 요청 재발행용이다."""
        key = _OWNER_KEY[container]
        return list(self._db.get_container_client(container).query_items(
            f"SELECT c.id, c.{key} AS pk, c._etag FROM c WHERE c._ts >= @since AND c._ts <= @until",
            parameters=[{"name": "@since", "value": since_ts}, {"name": "@until", "value": until_ts}],
            enable_cross_partition_query=True))

    def _query(self, container: str, sql: str, iso: str) -> list[dict[str, Any]]:
        return list(self._db.get_container_client(container).query_items(
            sql, parameters=[{"name": "@bound", "value": _string_bound(iso)}],
            enable_cross_partition_query=True))

    def prior_contact_slots(self, borrower: str, lo: str, hi: str) -> list[dict[str, str]]:
        loans = self._db.get_container_client("loans").query_items(
            "SELECT VALUE c.id FROM c WHERE c.applicant_id=@borrower",
            parameters=[{"name": "@borrower", "value": borrower}], enable_cross_partition_query=True)
        alerts = self._db.get_container_client("alerts")
        slots = []
        for loan_id in loans:
            slots.extend(alerts.query_items(
                'SELECT VALUE {"loan_id": c.loan_id, "ref": s["ref"], "alert_id": s.alert_id, '
                '"by": s["by"], "on": s["on"]} '
                'FROM c JOIN s IN c.contacts '
                """WHERE STARTSWITH(c.id, 'contacts-') AND s.status='sent' AND s["on"] >= @lo AND s["on"] <= @hi""",
                parameters=[{"name": "@lo", "value": lo}, {"name": "@hi", "value": hi}], partition_key=loan_id))
        return slots

    def read(self, container: str, item_id: str, partition_key: str) -> dict[str, Any] | None:
        from azure.cosmos.exceptions import CosmosResourceNotFoundError

        try:
            return self._db.get_container_client(container).read_item(item_id, partition_key=partition_key)
        except CosmosResourceNotFoundError:
            return None

    def replace(self, container: str, document: dict[str, Any], etag: str | None) -> bool:
        from azure.core import MatchConditions
        from azure.cosmos.exceptions import CosmosAccessConditionFailedError, CosmosResourceNotFoundError

        client = self._db.get_container_client(container)
        if etag is None:
            client.upsert_item(document)
            return True
        try:
            client.replace_item(document["id"], document, etag=etag, match_condition=MatchConditions.IfNotModified)
        except (CosmosAccessConditionFailedError, CosmosResourceNotFoundError):
            return False
        return True

    def replace_batch(self, container: str, partition_key: str, documents: list[dict[str, Any]]) -> bool:
        from azure.cosmos.exceptions import CosmosBatchOperationError

        operations = [
            ("replace", (d["id"], d), {"if_match_etag": d["_etag"]}) if d.get("_etag") else ("create", (d,))
            for d in documents
        ]
        try:
            self._db.get_container_client(container).execute_item_batch(
                batch_operations=operations, partition_key=partition_key)
        except CosmosBatchOperationError as exc:
            if exc.status_code in (404, 409, 412):
                return False
            raise
        return True


class BlobRawStore:
    def __init__(self, account_url: str, credential: Any) -> None:
        from azure.storage.blob import BlobServiceClient

        self._svc = BlobServiceClient(account_url, credential=credential)

    def open_container(self, container: str) -> None:
        # Only a fresh grant provisions its unique namespace, before it becomes discoverable.
        self._svc.get_container_client(container).create_container()

    def put_json(self, container: str, name: str, value: Any) -> None:
        client = self._svc.get_container_client(container)
        client.upload_blob(name, json.dumps(value, ensure_ascii=False).encode(), overwrite=True)

    def get_json(self, container: str, name: str) -> Any | None:
        from azure.core.exceptions import ResourceNotFoundError

        try:
            data = self._svc.get_blob_client(container, name).download_blob().readall()
        except ResourceNotFoundError:
            return None
        return json.loads(data)

    def manifest(self, container: str) -> list[dict[str, Any]] | None:
        from azure.core.exceptions import ResourceNotFoundError

        client = self._svc.get_container_client(container)
        try:
            names = sorted(b.name for b in client.list_blobs())
        except ResourceNotFoundError:
            return None
        out = []
        for name in names:
            data = client.download_blob(name).readall()
            out.append({"name": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        return out

    def delete_container(self, container: str) -> bool:
        from azure.core.exceptions import ResourceNotFoundError

        client = self._svc.get_container_client(container)
        try:
            # 컨테이너 삭제는 202로 끝나고 실제 제거는 나중이라, blob을 먼저 지워야 바로 빈 것으로 검증된다.
            for blob in list(client.list_blobs()):
                client.delete_blob(blob.name)
            client.delete_container()
        except ResourceNotFoundError:
            return False
        return True


class StorageQueueSender:
    """함수 앱 호스트 저장소 큐. host.json이 messageEncoding=none이라 JSON 원문을 보낸다."""

    def __init__(self, account_url: str, credential: Any) -> None:
        from azure.storage.queue import QueueServiceClient

        self._svc = QueueServiceClient(account_url, credential=credential)

    def send(self, queue: str, message: dict[str, Any]) -> None:
        self._svc.get_queue_client(queue).send_message(json.dumps(message, ensure_ascii=False))


class BusQueueSender:
    """QueueSender를 Service Bus 큐로 보낸다. MessageId는 본문의 message_id, 없으면 새 UUID다."""

    def __init__(self, bus: BusSender) -> None:
        self._bus = bus

    def send(self, queue: str, message: dict[str, Any]) -> None:
        self._bus.send(Envelope(queue, message, message.get("message_id") or uuid.uuid4().hex))


class ServiceBusPublisher:
    def __init__(self, fqdn: str, credential: Any) -> None:
        from azure.servicebus import ServiceBusClient

        self._client = ServiceBusClient(fqdn, credential)

    def publish(
        self, topic: str, message: dict[str, Any], message_id: str, session_id: str | None = None
    ) -> None:
        from azure.servicebus import ServiceBusMessage

        with self._client.get_topic_sender(topic) as sender:
            sender.send_messages(
                ServiceBusMessage(
                    json.dumps(message, ensure_ascii=False),
                    message_id=message_id,
                    content_type="application/json",
                    subject=message.get("type"),
                    session_id=session_id,
                )
            )


def load_pseudonym_key(env: Mapping[str, str], credential: Any) -> bytes:
    if value := env.get("PSEUDONYM_KEY"):
        return value.encode()
    from azure.keyvault.secrets import SecretClient

    return SecretClient(env["KEYVAULT_URI"], credential).get_secret(PSEUDONYM_SECRET).value.encode()


def sandbox_runner(env: Mapping[str, str], token: Callable[[str], str]) -> SandboxRunner | None:
    """SANDBOX_GROUP이 있으면 분석가 run_python용 SandboxRunner를 만든다. 클라이언트는 첫 호출 때 만든다."""
    group = env.get("SANDBOX_GROUP")
    if not group:
        return None
    timeout_s = int(env.get("SANDBOX_TIMEOUT_S") or 120)
    subscription_id = env.get("SANDBOX_SUBSCRIPTION_ID") or env.get("AZURE_SUBSCRIPTION_ID")
    resource_group = env.get("SANDBOX_RESOURCE_GROUP") or env.get("AZURE_RESOURCE_GROUP")
    if not subscription_id or not resource_group:
        raise ValueError("SANDBOX_GROUP requires a subscription and resource group")

    def client() -> RestSandboxGroupClient:
        return RestSandboxGroupClient(
            endpoint_for_region(env.get("SANDBOX_REGION") or "koreacentral"),
            lambda: token(SANDBOX_SCOPE),
            subscription_id=subscription_id,
            resource_group=resource_group,
            sandbox_group=group,
            exec_timeout=timeout_s + 60,
        )

    return SandboxRunner(client, tier=env.get("SANDBOX_TIER") or "S", timeout_s=timeout_s,
                         disk=env.get("SANDBOX_DISK") or "ubuntu", disk_id=env.get("SANDBOX_DISK_ID") or None)


def agent_settings(env: Mapping[str, str], token: Callable[[str], str]) -> dict[str, Any]:
    """Foundry 에이전트·Decision·모델 설정. 엔드포인트가 없으면 해당 기능은 꺼진다."""
    settings: dict[str, Any] = {}
    code_runtime = env.get("ANALYST_CODE_RUNTIME") or "foundry"
    if code_runtime not in CODE_RUNTIMES:
        raise ValueError(f"Unknown ANALYST_CODE_RUNTIME: {code_runtime}")
    # 플래그를 foundry로 되돌려도 SANDBOX_GROUP이 있으면 남은 sandbox:<id> 대상을 동의 삭제가 지울 수 있다.
    sandbox = sandbox_runner(env, token)
    if code_runtime == "sandbox" and sandbox is None:
        raise ValueError("ANALYST_CODE_RUNTIME=sandbox requires SANDBOX_GROUP")
    if sandbox is not None:
        settings["sandbox"] = sandbox
    if endpoint := env.get("AI_PROJECT_ENDPOINT"):
        agents = FoundryAgents(endpoint, lambda: token(FOUNDRY_SCOPE), sandbox=sandbox)
        # AI 게이트웨이가 켜지면 에이전트 정의의 모델을 gw-<agent>/<model>로 바꿔 APIM을 거친다.
        settings["agents"] = GatewayRunner(agents) if gateway_enabled(env) else agents
        settings["analyst_model"] = env.get("ANALYST_MODEL", ANALYST_MODEL)
        settings["reviewer_model"] = env.get("REVIEWER_MODEL", REVIEWER_MODEL)
        settings["ew_model"] = env.get("EW_MODEL", EW_MODEL)
        settings["collections_model"] = env.get("COLLECTIONS_MODEL", COLLECTIONS_MODEL)
        settings["notice_model"] = env.get("NOTICE_MODEL", NOTICE_MODEL)
        settings["classifier_model"] = env.get("CLASSIFIER_MODEL", CLASSIFIER_MODEL)
        settings["translate_model"] = env.get("TRANSLATE_MODEL", TRANSLATE_MODEL)
        settings["translator"] = Translator(settings["agents"], settings["translate_model"])
    if env.get("AI_ACCOUNT_ENDPOINT") and (deployment := env.get("DECISION_DEPLOYMENT")):
        settings["decider"] = DecisionClient(decision_base(env), deployment, lambda: token(COGNITIVE_SCOPE))
    if code_runtime == "sandbox":
        settings["analyst_code_runtime"] = code_runtime
    return settings


def _assemble(env: Mapping[str, str], credential: Any, cosmos: CosmosStore, store: DocumentStore, *,
              events: ServiceBusPublisher | None, queue: Any, bus: ServiceBusSender | None) -> Deps:
    return Deps(
        store=store,
        raw=BlobRawStore(env["DATA_BLOB_ENDPOINT"], credential),
        mock=HttpMockApi(env["MOCKAPI_URL"]),
        policy=HttpPolicyApi(env["POLICY_URL"], breaker=CircuitBreaker(on_change=telemetry.circuit_changed)),
        events=events,
        pseudonym_key=load_pseudonym_key(env, credential),
        cache=StoreCache(cosmos),
        clock=lambda: datetime.now(KST),
        queue=queue,
        bus=bus,
        week_pace_seconds=float(env.get("REPLAY_WEEK_SECONDS", REPLAY_WEEK_SECONDS)),
        collections_auto_send=env.get("COLLECTIONS_AUTO_SEND", "true").lower() != "false",
        **agent_settings(env, lambda scope: credential.get_token(scope).token),
    )


def build_deps(env: Mapping[str, str] = os.environ) -> Deps:
    """Service Bus 워커(python -m runtime)용 Deps. 버스 사용 여부는 SERVICEBUS_ENABLED로 정한다."""
    from azure.identity import ManagedIdentityCredential

    credential = ManagedIdentityCredential(client_id=env["AZURE_CLIENT_ID"])
    cosmos = CosmosStore(env["COSMOS_ENDPOINT"], env["COSMOS_DATABASE"], credential)
    if not is_bus_enabled(env):
        return _assemble(env, credential, cosmos, cosmos, events=None, queue=None, bus=None)
    # 프로세스마다 sender 하나를 만들어 모든 처리기가 함께 쓴다(워커가 종료 때 닫는다).
    bus = ServiceBusSender(env["SERVICEBUS_FQDN"], credential)
    # 번역 대상 문서를 쓰면 pretranslate 큐에 요청을 낸다(스펙 5.7).
    return _assemble(env, credential, cosmos, PublishingStore(cosmos, bus),
                     events=ServiceBusPublisher(env["SERVICEBUS_FQDN"], credential),
                     queue=BusQueueSender(bus), bus=bus)


def build_function_deps(env: Mapping[str, str] = os.environ) -> Deps:
    """퇴역 전 Functions 앱용 Deps. 이전 규칙 그대로다.

    Functions 앱에는 SERVICEBUS_ENABLED가 없고 SERVICEBUS_FQDN만 있으므로, 이벤트 발행은 FQDN만 보고 켠다.
    예약 큐는 Storage Queue를 쓴다.
    """
    from azure.identity import ManagedIdentityCredential

    credential = ManagedIdentityCredential(client_id=env["AZURE_CLIENT_ID"])
    cosmos = CosmosStore(env["COSMOS_ENDPOINT"], env["COSMOS_DATABASE"], credential)
    fqdn = env.get("SERVICEBUS_FQDN")
    return _assemble(env, credential, cosmos, cosmos,
                     events=ServiceBusPublisher(fqdn, credential) if fqdn else None,
                     # 동의 수명주기 예약에 꼭 필요하다(없으면 시작하지 않는다).
                     queue=StorageQueueSender(env["QUEUE_ENDPOINT"], credential), bus=None)