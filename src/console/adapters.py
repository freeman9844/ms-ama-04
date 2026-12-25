"""콘솔의 Azure 어댑터(관리 ID). Azure SDK는 지연 import한다.

- Cosmos `applications`·`loans`·`alerts`·`consents`·`deletion_proofs`·`grievances`·`translations`:
  읽기 전용(Built-in Data Reader, 데이터베이스 범위)
- Blob 원천 데이터: 읽기 전용(실명 복원용)
- Service Bus(Data Sender): 신청·심사역 결정은 `journey` 세션 큐(세션 = 신청 번호), 재생·재구조화·이의제기는
  같은 이름의 큐에 보낸다. 동의 명령은 Cosmos `consent_commands` inbox에 먼저 쓰고 `consent` 큐에도 보낸다.
  SERVICEBUS_ENABLED가 꺼져 있으면(ops pause) 동의 명령은 inbox에만 남기고 나머지 쓰기는 503(Paused)이다.
- Foundry 에이전트(심사역 채팅·영문 화면 기계 번역): Azure AI User, 계정 범위(AI_PROJECT_ENDPOINT·CHAT_MODEL이 있을 때만)
"""

import json
import logging
import os
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from console.app import ConsoleDeps
from console.auth import AUDITOR, CREDIT_MANAGER, CREDIT_OFFICER, Principal
from console.route_context import STATUS_LIMIT, Paused
from runtime.bus import BusSender, Envelope, is_bus_enabled
from shared.consent_inbox import INBOX_CONTAINER, envelope_for, inbox_doc
from shared.portfolio import portfolio_sql
from opsmetrics.projection import project
from shared.deletion import proof_is_current
from shared.opinions import opinion_state

APPLICATIONS = "applications"
LOANS = "loans"
ALERTS = "alerts"
CONSENTS = "consents"
PROOFS = "deletion_proofs"
GRIEVANCES = "grievances"
TRANSLATIONS = "translations"
PSEUDONYM_SECRET = "pseudonym-key"
# 홈 신청 목록은 배포 smoke(ID smoke-*)와 부하 측정·장애 주입(source load·fault) 신청을 뺀다.
# source가 없거나 null인 문서(심사역·고객 신청, 예전 문서)는 남긴다.
_OPINION = ('IIF(IS_OBJECT(c.assessment), {"schema_version": c.assessment.schema_version, '
            '"review": {"passed": c.assessment.review.passed = true AND NOT IS_DEFINED(c.assessment.proposed_structure)}, '
            '"recommendation": c.assessment.recommendation}, null) AS opinion')
APPLICATION_SCOPE = portfolio_sql(cents="requested_amount_cents")
LOAN_SCOPE = portfolio_sql(cents="amount_cents")


REAL_ONLY = "NOT STARTSWITH(c.id, 'smoke-') AND (NOT IS_STRING(c.source) OR c.source NOT IN ('load', 'fault'))"
_LIST_QUERY = (
    "SELECT TOP @limit c.id, c.applicant_id, c.status, c.product_version, c.currency, c.language, "
    "c.requested_amount_cents, c.updated_at, c.source, {\"reason\": c.withdrawal.reason} AS withdrawal, "
    f"{_OPINION} FROM c "
    f"WHERE {{scope}} AND {REAL_ONLY} "
    "ORDER BY c.updated_at DESC"
)
# 홈 통계는 모든 신청(테스트 포함)을 집계한다. 상태·권고만 읽고, 문서가 아주 많아져도 화면 하나가 RU·메모리를
# 끝없이 쓰지 않게 최신 STATUS_LIMIT건(route_context)에서 멈춘다.
# 고객 콘솔의 셀러별 신청·동의·이의제기 목록 상한. 데모 셀러 한 명이 수백 건을 넘을 일은 없지만 무제한 조회는 막는다.
APPLICANT_LIMIT = 100
_STATUS_QUERY = f"SELECT TOP @limit c.status, {_OPINION} FROM c WHERE {{scope}} ORDER BY c.updated_at DESC"
LIST_QUERY = _LIST_QUERY.replace("{scope}", APPLICATION_SCOPE)
STATUS_QUERY = _STATUS_QUERY.replace("{scope}", APPLICATION_SCOPE)
APPLICANT_APPLICATIONS_QUERY = (f"SELECT TOP @limit * FROM c WHERE c.applicant_id = @applicant AND {APPLICATION_SCOPE} "
                                "ORDER BY c.updated_at DESC")


def _opinion_row(row: dict[str, Any]) -> dict[str, Any]:
    row = dict(row)
    row["recommendation"] = opinion_state(row.pop("opinion", None))
    return row


class CosmosApplications:
    def __init__(self, container: Any) -> None:
        self._container = container

    def list_recent(self, limit: int) -> list[dict[str, Any]]:
        items = self._container.query_items(
            query=LIST_QUERY,
            parameters=[{"name": "@limit", "value": limit}], enable_cross_partition_query=True
        )
        return [_opinion_row(row) for row in items]

    def list_status_rows(self) -> list[dict[str, Any]]:
        items = self._container.query_items(
            query=STATUS_QUERY, parameters=[{"name": "@limit", "value": STATUS_LIMIT}],
            enable_cross_partition_query=True
        )
        return [_opinion_row(row) for row in items]

    def for_applicant(self, applicant_id: str) -> list[dict[str, Any]]:
        return list(self._container.query_items(
            query=APPLICANT_APPLICATIONS_QUERY,
            parameters=[{"name": "@applicant", "value": applicant_id}, {"name": "@limit", "value": APPLICANT_LIMIT}],
            enable_cross_partition_query=True))

    def get(self, application_id: str) -> dict[str, Any] | None:
        try:
            return self._container.read_item(item=application_id, partition_key=application_id)
        except Exception as e:  # noqa: BLE001 - SDK를 import하지 않고 404만 None으로 바꾼다
            if getattr(e, "status_code", None) == 404:
                return None
            raise


_LOANS_QUERY = (
    "SELECT TOP @limit c.id, c.applicant_id, c.industry, c.amount_cents, c.currency, "
    "c.product_version, c.language, c.tenor_months, c.updated_at, "
    "c.monitoring.status AS monitoring_status, ARRAY_LENGTH(c.monitoring.alert_ids) AS alerts "
    "FROM c WHERE {scope} ORDER BY c.updated_at DESC"
)
LOANS_QUERY = _LOANS_QUERY.format(scope=LOAN_SCOPE)
# 같은 파티션(loan_id)에 연락 기록 문서(contacts-*)도 있어 id 접두사로 경보(ew-)와 미납 추심 건(rc-)만 고른다.
ALERTS_QUERY = (
    "SELECT * FROM c WHERE c.replay_id = @replay AND (STARTSWITH(c.id, 'ew-') OR STARTSWITH(c.id, 'rc-'))"
)


class CosmosMonitoring:
    def __init__(self, loans: Any, alerts: Any) -> None:
        self._loans = loans
        self._alerts = alerts

    def list_loans(self, limit: int) -> list[dict[str, Any]]:
        items = self._loans.query_items(
            query=LOANS_QUERY, parameters=[{"name": "@limit", "value": limit}],
            enable_cross_partition_query=True
        )
        return list(items)

    def get_loan(self, loan_id: str) -> dict[str, Any] | None:
        try:
            return self._loans.read_item(item=loan_id, partition_key=loan_id)
        except Exception as e:  # noqa: BLE001 - SDK를 import하지 않고 404만 None으로 바꾼다
            if getattr(e, "status_code", None) == 404:
                return None
            raise

    def list_alerts(self, loan_id: str, replay_id: str) -> list[dict[str, Any]]:
        items = self._alerts.query_items(
            query=ALERTS_QUERY, parameters=[{"name": "@replay", "value": replay_id}], partition_key=loan_id
        )
        return list(items)

    def get_contacts(self, loan_id: str, replay_id: str) -> dict[str, Any] | None:
        """재생의 차주 연락 기록 문서(contacts-{replay_id}) 점 읽기. 단계 자동 안내 문구를 여기서 찾는다."""
        return _read_or_none(self._alerts, f"contacts-{replay_id}", loan_id)


_CONSENTS_BY_APPLICANT = ("SELECT TOP @limit * FROM c WHERE {scope} AND IS_STRING(c.consent_id) "
                          "AND IS_STRING(c.application_id) AND c.applicant_id = @applicant ORDER BY c.granted_at DESC")
CONSENTS_BY_APPLICANT = _CONSENTS_BY_APPLICANT.format(scope=portfolio_sql())
CONSENTS_BY_APPLICATION = "SELECT * FROM c WHERE c.application_id = @application ORDER BY c.granted_at DESC"
# 목록에는 차주가 쓴 이의 내용(text)을 싣지 않는다.
_GRIEVANCES_QUERY = (
    "SELECT TOP @limit c.id, c.grievance_id, c.application_id, c.applicant_id, c.status, c.submitted_at, "
    "c.resolved_at FROM c WHERE {scope} AND IS_STRING(c.grievance_id) AND IS_STRING(c.application_id) "
    "ORDER BY c.submitted_at DESC"
)
_GRIEVANCES_BY_APPLICANT = ("SELECT TOP @limit * FROM c WHERE {scope} AND IS_STRING(c.grievance_id) "
                            "AND IS_STRING(c.application_id) AND c.applicant_id = @applicant ORDER BY c.submitted_at DESC")
GRIEVANCES_QUERY = _GRIEVANCES_QUERY.format(scope=portfolio_sql())
GRIEVANCES_BY_APPLICANT = _GRIEVANCES_BY_APPLICANT.format(scope=portfolio_sql())


def _read_or_none(container: Any, item: str, partition_key: str) -> dict[str, Any] | None:
    try:
        return container.read_item(item=item, partition_key=partition_key)
    except Exception as e:  # noqa: BLE001 - SDK를 import하지 않고 404만 None으로 바꾼다
        if getattr(e, "status_code", None) == 404:
            return None
        raise


class CosmosPrivacy:
    """동의(consents), 삭제 증명(deletion_proofs), 이의제기(grievances) 읽기."""

    def __init__(self, consents: Any, proofs: Any, grievances: Any) -> None:
        self._consents = consents
        self._proofs = proofs
        self._grievances = grievances

    @staticmethod
    def _query(container: Any, query: str, name: str, value: Any, limit: int | None = None) -> list[dict[str, Any]]:
        parameters = [{"name": name, "value": value}]
        if limit is not None:
            parameters.append({"name": "@limit", "value": limit})
        items = container.query_items(query=query, parameters=parameters, enable_cross_partition_query=True)
        return list(items)

    def consents_for_applicant(self, applicant_id: str) -> list[dict[str, Any]]:
        return self._query(self._consents, CONSENTS_BY_APPLICANT, "@applicant", applicant_id, APPLICANT_LIMIT)

    def consents_for_application(self, application_id: str) -> list[dict[str, Any]]:
        return self._query(self._consents, CONSENTS_BY_APPLICATION, "@application", application_id)

    def get_consent(self, consent_id: str) -> dict[str, Any] | None:
        return _read_or_none(self._consents, consent_id, consent_id)

    def get_proof(self, consent_id: str) -> dict[str, Any] | None:
        proof = _read_or_none(self._proofs, consent_id, consent_id)
        if proof and proof.get("complete") and not proof_is_current(self.get_consent(consent_id), proof):
            return {**proof, "complete": False, "items": [
                {**i, "verified": False, "outcome": "pending"} if i["kind"] == "raw_container" else i
                for i in proof.get("items", [])]}
        return proof

    def list_grievances(self, limit: int) -> list[dict[str, Any]]:
        return self._query(self._grievances, GRIEVANCES_QUERY, "@limit", limit)

    def grievances_for_applicant(self, applicant_id: str) -> list[dict[str, Any]]:
        return self._query(self._grievances, GRIEVANCES_BY_APPLICANT, "@applicant", applicant_id, APPLICANT_LIMIT)

    def get_grievance(self, application_id: str, grievance_id: str) -> dict[str, Any] | None:
        return _read_or_none(self._grievances, grievance_id, application_id)


TRANSLATIONS_QUERY = "SELECT c.id, c.lang, c.text FROM c WHERE c.lang = @lang"


class CosmosTranslations:
    """사전 번역(translations, 파티션 /owner_id) 읽기 전용. 한 owner의 id → lang 언어 번역문.

    lang이 없거나 옛 en 키만 있는 문서(대상 언어 전환 전 모양)는 정리 전까지 남아 있을 수 있어 건너뛴다.
    """

    def __init__(self, container: Any) -> None:
        self._container = container

    def for_owner(self, owner: str, lang: str) -> dict[str, str]:
        items = self._container.query_items(
            query=TRANSLATIONS_QUERY, parameters=[{"name": "@lang", "value": lang}], partition_key=owner
        )
        return {
            i["id"]: i["text"]
            for i in items
            if i.get("lang") == lang and isinstance(i.get("text"), str) and i["text"] and isinstance(i.get("id"), str)
        }


RUNS_QUERY = "SELECT DISTINCT VALUE c.run_id FROM c WHERE {scope} AND IS_STRING(c.run_id)"
RUN_DOCS_QUERY = "SELECT * FROM c WHERE {scope} AND c.run_id = @run"
RECENT_DOCS_QUERY = "SELECT TOP @limit * FROM c WHERE {scope} AND IS_STRING(c.received_at) ORDER BY c.received_at DESC"


class CosmosOps:
    """측정 실행별·최근 신청 투영(applications 읽기 전용). 원문 필드는 project()가 버린다."""

    def __init__(self, applications: Any) -> None:
        self._applications = applications

    def runs(self) -> list[str]:
        return list(self._applications.query_items(query=RUNS_QUERY.format(scope=APPLICATION_SCOPE), enable_cross_partition_query=True))

    def by_run(self, run_id: str) -> list[dict[str, Any]]:
        items = self._applications.query_items(
            query=RUN_DOCS_QUERY.format(scope=APPLICATION_SCOPE), parameters=[{"name": "@run", "value": run_id}], enable_cross_partition_query=True
        )
        return [project(d) for d in items]

    def recent(self, limit: int) -> list[dict[str, Any]]:
        items = self._applications.query_items(
            query=RECENT_DOCS_QUERY.format(scope=APPLICATION_SCOPE), parameters=[{"name": "@limit", "value": limit}], enable_cross_partition_query=True
        )
        return [project(d) for d in items]


class BlobRawStore:
    def __init__(self, account_url: str, credential: Any) -> None:
        from azure.storage.blob import BlobServiceClient

        self._svc = BlobServiceClient(account_url, credential=credential)

    def get_json(self, container: str, name: str) -> Any | None:
        from azure.core.exceptions import ResourceNotFoundError

        try:
            data = self._svc.get_blob_client(container, name).download_blob().readall()
        except ResourceNotFoundError:
            return None
        return json.loads(data)


# 콘솔 이미지에는 journey 패키지가 없어 큐 이름을 여기 둔다(journey.wake.JOURNEY_QUEUE와 같은 값).
JOURNEY_QUEUE = "journey"
CONSENT_COMMANDS = "consent-commands"
log = logging.getLogger(__name__)


class ConsoleBusSender:
    """경로의 `deps.queue.send(큐, 본문)`을 Service Bus 메시지로 옮긴다. 경로 코드는 큐 이름만 안다.

    - applications-start → `journey`, MessageId `start:<신청>`(같은 신청 재전송은 중복 제거)
    - officer-decisions → `journey`, MessageId `decision:<uuid>`(제출마다 새 ID, 세대 검사 예외)
    - consent-commands → inbox 문서 먼저, 버스가 켜져 있으면 `consent` 큐에도
    - 나머지 큐 → 같은 이름, MessageId `<큐>:<uuid>`(재생 워커는 이 ID를 명령 ID로 쓴다)
    """

    def __init__(self, bus: BusSender | None, inbox: Any,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._bus = bus
        self.inbox = inbox
        self._clock = clock

    @property
    def paused(self) -> bool:
        return self._bus is None

    def send(self, queue: str, message: dict[str, Any]) -> None:
        if queue == CONSENT_COMMANDS:
            self._consent(message)
            return
        if self._bus is None:
            raise Paused()
        self._bus.send(self._envelope(queue, message))

    def _consent(self, command: dict[str, Any]) -> None:
        # job-wake가 received_at을 UTC ISO 문자열로 비교하므로 UTC 시계를 쓴다.
        doc = inbox_doc(command, self._clock())
        self.inbox.create_item(body=doc)
        if self._bus is None:
            return
        try:
            self._bus.send(envelope_for(doc))
        except Exception as exc:  # inbox가 원본이다. 못 보낸 명령은 job-wake가 유예 시간 뒤 집는다.
            log.warning("동의 명령 버스 송신 실패, inbox로 처리: %s", type(exc).__name__)

    @staticmethod
    def _envelope(queue: str, message: dict[str, Any]) -> Envelope:
        if queue == "applications-start":
            application_id = message["application_id"]
            return Envelope(JOURNEY_QUEUE, message, f"start:{application_id}", application_id)
        if queue == "officer-decisions":
            return Envelope(JOURNEY_QUEUE, message, f"decision:{uuid4()}", message["application_id"])
        return Envelope(queue, message, f"{queue}:{uuid4()}")


def _cosmos_database(endpoint: str, database: str, credential: Any) -> Any:
    from azure.cosmos import CosmosClient

    return CosmosClient(endpoint, credential=credential).get_database_client(database)


def ServiceBusSender(fqdn: str, credential: Any) -> BusSender:  # noqa: N802 - 테스트에서 바꿔 끼우는 래퍼
    from runtime.bus import ServiceBusSender as Sender

    return Sender(fqdn, credential)


def load_pseudonym_key(env: Mapping[str, str], credential: Any) -> bytes:
    if value := env.get("PSEUDONYM_KEY"):
        return value.encode()
    from azure.keyvault.secrets import SecretClient

    return SecretClient(env["KEYVAULT_URI"], credential).get_secret(PSEUDONYM_SECRET).value.encode()


def ManagedIdentityCredential(**kwargs: Any) -> Any:  # noqa: N802 - 테스트에서 바꿔 끼우는 지연 import 래퍼
    from azure.identity import ManagedIdentityCredential as Credential

    return Credential(**kwargs)


FOUNDRY_SCOPE = "https://ai.azure.com/.default"
CHAT_TIMEOUT_S = 60.0


def build_chat(env: Mapping[str, str], credential: Any) -> Any | None:
    """AI_PROJECT_ENDPOINT와 CHAT_MODEL이 모두 있을 때만 심사역 채팅을 켠다. 게이트웨이 설정은 오케스트레이터와 같다."""
    if not (env.get("AI_PROJECT_ENDPOINT") and env.get("CHAT_MODEL")):
        return None
    from agents.gateway import GatewayRunner, gateway_enabled
    from agents.manual_search import build_retriever
    from agents.officer_chat import OfficerChat
    from agents.runtime import FoundryAgents

    runner: Any = FoundryAgents(env["AI_PROJECT_ENDPOINT"], lambda: credential.get_token(FOUNDRY_SCOPE).token,
                                timeout=CHAT_TIMEOUT_S)
    if gateway_enabled(env):
        runner = GatewayRunner(runner)
    return OfficerChat(runner, env["CHAT_MODEL"], build_retriever(env, credential))


def build_translator(env: Mapping[str, str], credential: Any) -> Any | None:
    """영문 화면 기계 번역. 모델은 TRANSLATE_MODEL(없으면 CHAT_MODEL)이고 게이트웨이 연결은 gw-translator다."""
    model = env.get("TRANSLATE_MODEL") or env.get("CHAT_MODEL")
    if not (env.get("AI_PROJECT_ENDPOINT") and model):
        return None
    from agents.gateway import GatewayRunner, gateway_enabled
    from agents.runtime import FoundryAgents
    from agents.translator import Translator

    runner: Any = FoundryAgents(env["AI_PROJECT_ENDPOINT"], lambda: credential.get_token(FOUNDRY_SCOPE).token,
                                timeout=CHAT_TIMEOUT_S)
    if gateway_enabled(env):
        runner = GatewayRunner(runner)
    return Translator(runner, model)


REQUIRED_ENV = ("AZURE_CLIENT_ID", "COSMOS_ENDPOINT", "COSMOS_DATABASE", "DATA_BLOB_ENDPOINT")
CONSOLE_ROLES = (CREDIT_OFFICER, CREDIT_MANAGER, AUDITOR)


def demo_principal(env: Mapping[str, str]) -> Principal | None:
    """CONSOLE_AUTH_MODE=demo(Easy Auth 끔)이면 CONSOLE_DEMO_ROLE(기본 CreditOfficer)의 고정 주체."""
    mode = env.get("CONSOLE_AUTH_MODE", "easyauth")
    if mode == "easyauth":
        return None
    if mode != "demo":
        raise ValueError(f"CONSOLE_AUTH_MODE는 easyauth 또는 demo입니다: {mode}")
    role = env.get("CONSOLE_DEMO_ROLE", CREDIT_OFFICER)
    if role not in CONSOLE_ROLES:
        raise ValueError(f"CONSOLE_DEMO_ROLE은 {', '.join(CONSOLE_ROLES)} 중 하나입니다: {role}")
    return Principal(user_id="demo-operator", name="Demo operator", roles=frozenset({role}))


def build_deps(env: Mapping[str, str] = os.environ) -> ConsoleDeps:
    from console.system_azure import build_system  # system_azure가 이 모듈의 상수를 import하므로 지연 import한다

    cfg = {name: env[name] for name in REQUIRED_ENV}
    demo = demo_principal(env)
    credential = ManagedIdentityCredential(client_id=cfg["AZURE_CLIENT_ID"])
    db = _cosmos_database(cfg["COSMOS_ENDPOINT"], cfg["COSMOS_DATABASE"], credential)
    bus = ServiceBusSender(env["SERVICEBUS_FQDN"], credential) if is_bus_enabled(env) else None
    return ConsoleDeps(
        store=CosmosApplications(db.get_container_client(APPLICATIONS)),
        monitoring=CosmosMonitoring(db.get_container_client(LOANS), db.get_container_client(ALERTS)),
        privacy=CosmosPrivacy(*(db.get_container_client(name) for name in (CONSENTS, PROOFS, GRIEVANCES))),
        raw=BlobRawStore(cfg["DATA_BLOB_ENDPOINT"], credential),
        queue=ConsoleBusSender(bus, db.get_container_client(INBOX_CONTAINER)),
        pseudonym_key=load_pseudonym_key(env, credential),
        demo_principal=demo,
        demo_login=env.get("CONSOLE_DEMO_LOGIN") == "true",
        demo_password=env.get("CONSOLE_DEMO_PASSWORD") or None,
        usd_origination_enabled=env.get("USD_ORIGINATION_ENABLED") == "true",
        ops=CosmosOps(db.get_container_client(APPLICATIONS)),
        translations=CosmosTranslations(db.get_container_client(TRANSLATIONS)),
        chat=build_chat(env, credential),
        translator=build_translator(env, credential),
        system=build_system(env, credential, db),
    )
