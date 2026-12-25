import secrets
from datetime import UTC, datetime

import pytest

from console.adapters import (
    ALERTS_QUERY,
    APPLICANT_APPLICATIONS_QUERY,
    APPLICANT_LIMIT,
    LIST_QUERY,
    CONSENTS_BY_APPLICANT,
    CONSENTS_BY_APPLICATION,
    GRIEVANCES_BY_APPLICANT,
    GRIEVANCES_QUERY,
    LOANS_QUERY,
    STATUS_LIMIT,
    STATUS_QUERY,
    ConsoleBusSender,
    CosmosApplications,
    CosmosMonitoring,
    CosmosPrivacy,
    build_deps,
)
from console.route_context import Paused
from journey.driver import event_from_message
from shared.contracts import USD_V1

DEMO_PW = secrets.token_hex(8)  # 코드에 비밀번호 문자열을 남기지 않습니다(비밀 탐지 오탐 방지).


class FakeContainer:
    def __init__(self, items=None, missing=False):
        self.items = items or []
        self.missing = missing
        self.calls = []

    def query_items(self, query, parameters=None, enable_cross_partition_query=None, partition_key=None):
        self.calls.append(("query", query, parameters, enable_cross_partition_query or partition_key))
        return iter(self.items)

    def read_item(self, item, partition_key):
        self.calls.append(("read", item, partition_key))
        if self.missing:
            raise NotFound()
        return {"id": item}


class NotFound(Exception):
    status_code = 404


class FakeDbAny:
    def get_container_client(self, name):
        return FakeContainer()


def test_list_recent_queries_projection_across_partitions():
    container = FakeContainer([{"id": "app-1"}])
    assert CosmosApplications(container).list_recent(50) == [{"id": "app-1", "recommendation": "none"}]
    kind, query, params, cross = container.calls[0]
    assert (kind, query, cross) == ("query", LIST_QUERY, True)
    assert params == [{"name": "@limit", "value": 50}]
    assert "ORDER BY c.updated_at DESC" in query and "c.assessment.recommendation" in query
    assert "c.source" in query
    assert "c.assessment " not in query.replace("c.assessment.recommendation", "")
    # 목록 상태 라벨에는 철회 사유만 필요하다. 동의 ID·요청자는 읽지 않는다.
    assert '{"reason": c.withdrawal.reason} AS withdrawal' in query
    assert "c.withdrawal " not in query and "c.withdrawal," not in query


def test_list_recent_excludes_smoke_load_and_fault_runs():
    where = LIST_QUERY.split(" WHERE ", 1)[1].split(" ORDER BY ")[0]
    assert "NOT STARTSWITH(c.id, 'smoke-')" in where
    assert "NOT IS_STRING(c.source) OR c.source NOT IN ('load', 'fault')" in where


def test_list_status_rows_reads_every_application_with_minimal_projection():
    container = FakeContainer([{"status": "approved", "opinion": {"recommendation": "approve"}}])
    assert CosmosApplications(container).list_status_rows() == [{"status": "approved", "recommendation": "legacy"}]
    kind, query, params, cross = container.calls[0]
    assert (kind, query, params, cross) == ("query", STATUS_QUERY, [{"name": "@limit", "value": STATUS_LIMIT}], True)
    assert "c.assessment.schema_version" in query and "c.assessment.review.passed" in query
    assert query.startswith("SELECT TOP @limit ") and query.endswith("ORDER BY c.updated_at DESC")


def test_for_applicant_reads_newest_applications_up_to_cap():
    container = FakeContainer([{"id": "app-1"}])
    assert CosmosApplications(container).for_applicant("seller-1") == [{"id": "app-1"}]
    assert container.calls[0] == ("query", APPLICANT_APPLICATIONS_QUERY,
                                  [{"name": "@applicant", "value": "seller-1"}, {"name": "@limit", "value": APPLICANT_LIMIT}],
                                  True)
    assert APPLICANT_APPLICATIONS_QUERY.startswith("SELECT TOP @limit ")


def test_get_reads_by_application_partition_and_maps_missing_to_none():
    container = FakeContainer()
    assert CosmosApplications(container).get("app-1") == {"id": "app-1"}
    assert container.calls == [("read", "app-1", "app-1")]
    assert CosmosApplications(FakeContainer(missing=True)).get("app-x") is None


def test_monitoring_store_reads_loans_and_partitioned_alerts():
    loans, alerts = FakeContainer([{"id": "app-1"}]), FakeContainer([{"id": "ew-rp-1-w02"}])
    store = CosmosMonitoring(loans, alerts)
    assert store.list_loans(50) == [{"id": "app-1"}]
    assert loans.calls[0] == ("query", LOANS_QUERY, [{"name": "@limit", "value": 50}], True)
    assert store.get_loan("app-1") == {"id": "app-1"}
    assert CosmosMonitoring(FakeContainer(missing=True), alerts).get_loan("app-x") is None
    assert store.list_alerts("app-1", "rp-1") == [{"id": "ew-rp-1-w02"}]
    # 대출 파티션 안에서만 찾고, 연락 기록 문서(contacts-*)는 제외한다.
    assert alerts.calls[0] == ("query", ALERTS_QUERY, [{"name": "@replay", "value": "rp-1"}], "app-1")
    assert "STARTSWITH(c.id, 'ew-')" in ALERTS_QUERY
    # 연락 기록 문서는 같은 파티션에서 점 읽기로 따로 가져온다(없으면 None).
    assert store.get_contacts("app-1", "rp-1") == {"id": "contacts-rp-1"}
    assert alerts.calls[1] == ("read", "contacts-rp-1", "app-1")
    assert CosmosMonitoring(loans, FakeContainer(missing=True)).get_contacts("app-1", "rp-1") is None


def test_privacy_store_reads_consents_proofs_and_grievances():
    consents, proofs, grievances = FakeContainer([{"id": "c-1"}]), FakeContainer(), FakeContainer([{"id": "grv-1"}])
    store = CosmosPrivacy(consents, proofs, grievances)
    assert store.consents_for_applicant("seller-dailylook-01") == [{"id": "c-1"}]
    assert store.consents_for_application("app-1") == [{"id": "c-1"}]
    applicant = [{"name": "@applicant", "value": "seller-dailylook-01"}, {"name": "@limit", "value": APPLICANT_LIMIT}]
    assert consents.calls == [
        ("query", CONSENTS_BY_APPLICANT, applicant, True),
        ("query", CONSENTS_BY_APPLICATION, [{"name": "@application", "value": "app-1"}], True),
    ]
    assert store.get_consent("c-1") == {"id": "c-1"} and consents.calls[-1] == ("read", "c-1", "c-1")
    assert store.get_proof("c-1") == {"id": "c-1"} and proofs.calls[-1] == ("read", "c-1", "c-1")
    assert CosmosPrivacy(FakeContainer(missing=True), FakeContainer(missing=True), grievances).get_proof("c-x") is None
    assert store.list_grievances(50) == [{"id": "grv-1"}]
    assert store.grievances_for_applicant("seller-dailylook-01") == [{"id": "grv-1"}]
    assert grievances.calls == [
        ("query", GRIEVANCES_QUERY, [{"name": "@limit", "value": 50}], True),
        ("query", GRIEVANCES_BY_APPLICANT, applicant, True),
    ]
    assert all(q.startswith("SELECT TOP @limit ") for q in (CONSENTS_BY_APPLICANT, GRIEVANCES_BY_APPLICANT))
    # 이의제기는 신청 파티션(/application_id)에 있다.
    assert store.get_grievance("app-1", "grv-1") == {"id": "grv-1"}
    assert grievances.calls[-1] == ("read", "grv-1", "app-1")
    assert "c.text" not in GRIEVANCES_QUERY


USD = USD_V1.model_dump()
SENT_AT = datetime(2026, 12, 18, 1, 0, tzinfo=UTC)


class FakeBus:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def send(self, envelope):
        if self.fail:
            raise ConnectionError("bus down")
        self.sent.append(envelope)


class FakeInbox:
    def __init__(self):
        self.docs = []

    def create_item(self, body):
        self.docs.append(body)


def bus_sender(bus):
    inbox = FakeInbox()
    return ConsoleBusSender(bus, inbox, clock=lambda: SENT_AT), inbox


def test_start_goes_to_journey_with_session():
    bus = FakeBus()
    sender, inbox = bus_sender(bus)
    start = {**USD, "application_id": "app-1", "applicant_id": "seller-dailylook-01",
             "requested_amount_cents": 500_000, "requested_tenor_months": 6}
    sender.send("applications-start", start)
    [env] = bus.sent
    assert (env.queue, env.message_id, env.session_id, env.body) == ("journey", "start:app-1", "app-1", start)
    # 워커 진입점이 그대로 읽는 본문이어야 한다.
    application_id, event = event_from_message(env.body, env.session_id)
    assert (application_id, event.kind) == ("app-1", "start")
    assert inbox.docs == []


def test_decision_ids_are_unique_per_submission():
    bus = FakeBus()
    sender, _ = bus_sender(bus)
    decision = {"application_id": "app-1", "decision": {
        **USD, "decision": "approve", "officer_id": "o-1", "amount_cents": 250_000, "reason": "충분"}}
    sender.send("officer-decisions", decision)
    sender.send("officer-decisions", decision)
    first, second = bus.sent
    assert first.queue == second.queue == "journey" and first.session_id == second.session_id == "app-1"
    assert first.message_id.startswith("decision:") and second.message_id.startswith("decision:")
    assert first.message_id != second.message_id
    application_id, event = event_from_message(first.body, first.session_id)
    assert (application_id, event.kind, event.payload) == ("app-1", "officer_decision", decision["decision"])


def test_servicing_queues_keep_their_name_with_unique_ids():
    bus = FakeBus()
    sender, _ = bus_sender(bus)
    queues = ["monitoring-replay", "monitoring-replay", "restructure-decisions", "grievances", "grievance-decisions"]
    for queue in queues:
        sender.send(queue, {"loan_id": "app-1"})
    assert [e.queue for e in bus.sent] == queues
    # 재생 워커는 MessageId를 명령 ID로 쓴다. 제출마다 달라야 두 번째 재생이 중복으로 버려지지 않는다.
    assert len({e.message_id for e in bus.sent}) == len(queues)
    assert all(e.session_id is None for e in bus.sent)


def test_consent_command_writes_inbox_then_sends():
    bus = FakeBus()
    sender, inbox = bus_sender(bus)
    command = {**USD, "consent_id": "c-1", "action": "revoke", "requested_by": "borrower:s-1"}
    sender.send("consent-commands", command)
    [doc] = inbox.docs
    assert doc["consent_id"] == "c-1" and doc["command"] == command and doc["processed_at"] is None
    # job-wake는 UTC ISO 문자열로 비교한다.
    assert doc["received_at"] == SENT_AT.isoformat()
    [env] = bus.sent
    assert (env.queue, env.message_id, env.session_id, env.body) == ("consent", f"consent-cmd:{doc['id']}", "c-1", command)


def test_consent_command_when_paused_writes_inbox_only():
    sender, inbox = bus_sender(None)
    assert sender.paused
    sender.send("consent-commands", {**USD, "consent_id": "c-1", "action": "revoke", "requested_by": "x"})
    assert [d["consent_id"] for d in inbox.docs] == ["c-1"]


def test_consent_command_survives_bus_failure_after_inbox_write():
    # inbox가 원본이다. 버스 송신이 실패해도 job-wake가 2분 뒤 inbox에서 집는다.
    sender, inbox = bus_sender(FakeBus(fail=True))
    sender.send("consent-commands", {**USD, "consent_id": "c-1", "action": "revoke", "requested_by": "x"})
    assert len(inbox.docs) == 1


@pytest.mark.parametrize("queue", ["applications-start", "officer-decisions", "monitoring-replay",
                                   "restructure-decisions", "grievances", "grievance-decisions"])
def test_non_consent_sends_when_paused_raise_503(queue):
    sender, inbox = bus_sender(None)
    with pytest.raises(Paused) as caught:
        sender.send(queue, {"application_id": "app-1"})
    assert caught.value.status_code == 503
    assert caught.value.detail == "The system is paused. Please try again later."
    assert inbox.docs == []


def bus_env(enabled):
    return {"SERVICEBUS_ENABLED": "true", "SERVICEBUS_FQDN": "sb-x.servicebus.windows.net"} if enabled else {}


@pytest.mark.parametrize("enabled", [True, False])
def test_build_deps_wires_env(monkeypatch, enabled):
    made = {}

    class Recorder:
        def __init__(self, *args, **kwargs):
            made[type(self).__name__] = (args, kwargs)

    class FakeDb:
        def __init__(self, endpoint, db):
            self.where = (endpoint, db)

        def get_container_client(self, name):
            return (name, *self.where)

    for name in ("ManagedIdentityCredential", "CosmosApplications", "CosmosMonitoring", "CosmosPrivacy",
                 "BlobRawStore", "ServiceBusSender", "CosmosOps", "CosmosTranslations"):
        monkeypatch.setattr(f"console.adapters.{name}", type(name, (Recorder,), {}), raising=True)
    monkeypatch.setattr("console.adapters._cosmos_database", lambda endpoint, db, cred: FakeDb(endpoint, db))
    env = {
        "AZURE_CLIENT_ID": "cid", "COSMOS_ENDPOINT": "https://cos", "COSMOS_DATABASE": "lending",
        "DATA_BLOB_ENDPOINT": "https://blob", "PSEUDONYM_KEY": "k" * 32, **bus_env(enabled),
    }
    deps = build_deps(env)
    assert made["ManagedIdentityCredential"][1] == {"client_id": "cid"}
    assert made["CosmosApplications"][0] == (("applications", "https://cos", "lending"),)
    assert made["CosmosMonitoring"][0] == (("loans", "https://cos", "lending"), ("alerts", "https://cos", "lending"))
    assert made["CosmosPrivacy"][0] == tuple(
        (name, "https://cos", "lending") for name in ("consents", "deletion_proofs", "grievances"))
    assert made["BlobRawStore"][0][0] == "https://blob"
    assert isinstance(deps.queue, ConsoleBusSender)
    assert deps.queue.paused is not enabled
    assert deps.queue.inbox == ("consent_commands", "https://cos", "lending")
    assert ("ServiceBusSender" in made) is enabled
    if enabled:
        assert made["ServiceBusSender"][0][0] == "sb-x.servicebus.windows.net"
    assert deps.pseudonym_key == b"k" * 32
    assert made["CosmosOps"][0] == (("applications", "https://cos", "lending"),)
    assert made["CosmosTranslations"][0] == (("translations", "https://cos", "lending"),)
    assert deps.chat is None


def test_cosmos_translations_queries_single_partition():
    from console.adapters import TRANSLATIONS_QUERY, CosmosTranslations

    container = FakeContainer([
        {"id": "h1", "lang": "ko", "text": "매출 감소"},
        {"id": "h2", "lang": "ko", "text": ""},
        {"id": "h3", "lang": "ja", "text": "売上減少"},
        {"id": "old", "en": "Sales fell"},  # 대상 언어 전환 전 모양: 정리 전까지 남아 있어도 건너뛴다
        {"id": "h4", "lang": "ko", "text": None},
    ])
    assert CosmosTranslations(container).for_owner("app-1", "ko") == {"h1": "매출 감소"}
    assert container.calls == [("query", TRANSLATIONS_QUERY, [{"name": "@lang", "value": "ko"}], "app-1")]
    assert TRANSLATIONS_QUERY == "SELECT c.id, c.lang, c.text FROM c WHERE c.lang = @lang"


def test_cosmos_ops_lists_runs_and_projects_docs():
    from console.adapters import CosmosOps
    from shared.contracts import USD_V1

    class Container:
        def __init__(self):
            self.queries = []

        def query_items(self, query, parameters=None, enable_cross_partition_query=False):
            self.queries.append((query, parameters, enable_cross_partition_query))
            if "DISTINCT" in query:
                return iter(["load-20261102010000", "fault-20261102030000"])
            return iter([{"id": "a", "application_id": "a", "run_id": "load-20261102010000", **USD_V1.model_dump(),
                          "assembly": {"secret": "x"}, "policy": {"decision": "eligible", "max_amount_cents": 1}}])

    c = Container()
    ops = CosmosOps(c)
    assert ops.runs() == ["load-20261102010000", "fault-20261102030000"]
    docs = ops.by_run("load-20261102010000")
    assert docs[0]["application_id"] == "a" and "assembly" not in docs[0]
    assert docs[0]["policy"] == {"decision": "eligible", "reason_codes": []}
    assert c.queries[1][1] == [{"name": "@run", "value": "load-20261102010000"}]
    recent = ops.recent(100)
    assert recent[0]["application_id"] == "a" and "assembly" not in recent[0]
    assert "ORDER BY c.received_at DESC" in c.queries[2][0] and c.queries[2][1] == [{"name": "@limit", "value": 100}]
    assert all(q[2] for q in c.queries)


def test_build_deps_requires_endpoints():
    with pytest.raises(KeyError):
        build_deps({"AZURE_CLIENT_ID": "cid", "PSEUDONYM_KEY": "k" * 32})


BASE_ENV = {"AZURE_CLIENT_ID": "cid", "COSMOS_ENDPOINT": "https://cos", "COSMOS_DATABASE": "lending",
            "DATA_BLOB_ENDPOINT": "https://blob", "PSEUDONYM_KEY": "k" * 32}


@pytest.mark.parametrize("mode, role, expected", [
    (None, None, None),
    ("easyauth", None, None),
    ("demo", None, "CreditOfficer"),
    ("demo", "Auditor", "Auditor"),
])
def test_build_deps_demo_mode_principal(monkeypatch, mode, role, expected):
    monkeypatch.setattr("console.adapters.ManagedIdentityCredential", lambda **kw: None)
    monkeypatch.setattr("console.adapters._cosmos_database", lambda *a: FakeDbAny())
    monkeypatch.setattr("console.adapters.BlobRawStore", lambda *a: None)
    env = BASE_ENV | {k: v for k, v in {"CONSOLE_AUTH_MODE": mode, "CONSOLE_DEMO_ROLE": role}.items() if v}
    demo = build_deps(env).demo_principal
    assert (demo and sorted(demo.roles)) == ([expected] if expected else None)


@pytest.mark.parametrize("value, expected", [(None, False), ("false", False), ("true", True)])
def test_build_deps_demo_login_flag(monkeypatch, value, expected):
    monkeypatch.setattr("console.adapters.ManagedIdentityCredential", lambda **kw: None)
    monkeypatch.setattr("console.adapters._cosmos_database", lambda *a: FakeDbAny())
    monkeypatch.setattr("console.adapters.BlobRawStore", lambda *a: None)
    env = BASE_ENV | {"CONSOLE_AUTH_MODE": "demo"} | ({"CONSOLE_DEMO_LOGIN": value} if value else {})
    assert build_deps(env).demo_login is expected


@pytest.mark.parametrize("value, expected", [(None, None), ("", None), (DEMO_PW, DEMO_PW)])
def test_build_deps_demo_password(monkeypatch, value, expected):
    monkeypatch.setattr("console.adapters.ManagedIdentityCredential", lambda **kw: None)
    monkeypatch.setattr("console.adapters._cosmos_database", lambda *a: FakeDbAny())
    monkeypatch.setattr("console.adapters.BlobRawStore", lambda *a: None)
    env = BASE_ENV | {"CONSOLE_AUTH_MODE": "demo", "CONSOLE_DEMO_LOGIN": "true"}
    env |= {"CONSOLE_DEMO_PASSWORD": value} if value is not None else {}
    assert build_deps(env).demo_password == expected


@pytest.mark.parametrize("env", [{"CONSOLE_AUTH_MODE": "demo", "CONSOLE_DEMO_ROLE": "Admin"},
                                 {"CONSOLE_AUTH_MODE": "none"}])
def test_build_deps_rejects_unknown_auth_settings(monkeypatch, env):
    monkeypatch.setattr("console.adapters.ManagedIdentityCredential", lambda **kw: None)
    with pytest.raises(ValueError):
        build_deps(BASE_ENV | env)


class FakeCredential:
    def __init__(self):
        self.scopes = []

    def get_token(self, scope):
        self.scopes.append(scope)
        return type("Token", (), {"token": "tok"})()


def test_build_chat_needs_endpoint_and_model():
    from console.adapters import build_chat

    assert build_chat({}, FakeCredential()) is None
    assert build_chat({"AI_PROJECT_ENDPOINT": "https://p"}, FakeCredential()) is None
    assert build_chat({"CHAT_MODEL": "gpt-6-luna"}, FakeCredential()) is None


@pytest.mark.parametrize("gateway, routed", [({}, False),
                                            ({"AI_GATEWAY": "apim", "AI_GATEWAY_URL": "https://apim"}, True)])
def test_build_chat_wires_runtime(gateway, routed):
    from agents.gateway import GatewayRunner
    from agents.officer_chat import OfficerChat
    from agents.runtime import FoundryAgents
    from console.adapters import FOUNDRY_SCOPE, build_chat

    cred = FakeCredential()
    chat = build_chat({"AI_PROJECT_ENDPOINT": "https://p/api/projects/x", "CHAT_MODEL": "gpt-6-luna"} | gateway, cred)
    assert isinstance(chat, OfficerChat) and chat._spec.model == "gpt-6-luna"
    runner = chat._runner
    assert isinstance(runner, GatewayRunner) is routed
    inner = runner._inner if routed else runner
    assert isinstance(inner, FoundryAgents)
    assert inner._token() == "tok" and cred.scopes == [FOUNDRY_SCOPE] == ["https://ai.azure.com/.default"]


def test_build_chat_wires_manual_retriever(monkeypatch):
    from agents import manual_search
    from console.adapters import build_chat

    calls = []
    monkeypatch.setattr(manual_search, "build_retriever",
                        lambda env, credential: calls.append((env, credential)) or "retriever")
    env, cred = {"AI_PROJECT_ENDPOINT": "https://p", "CHAT_MODEL": "gpt-6-luna"}, FakeCredential()
    assert build_chat(env, cred)._retriever == "retriever" and calls == [(env, cred)]
