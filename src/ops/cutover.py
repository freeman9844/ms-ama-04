"""Durable → Service Bus 컷오버(스펙 5.9). 한 번 실행하는 이전 스크립트와 남은 Durable 인스턴스 종료.

진행 중인 Durable 인스턴스를 옮기지 않고 Cosmos 문서에서 새 상태(`run`, `lifecycle`)를 다시 만든다.
- 심사역 대기(awaiting_officer·escalated) 신청: `sla`로 `run`(phase=officer)과 `wake_at`을 채운다.
- 처리 중간(received~assessed) 신청: failed(error.stage=cutover)로 끝내고 재시작 start를 outbox에 넣는다.
  기존 should_start 규칙(실패 뒤 재시작)으로 드라이버가 세대를 올려 처음 단계부터 다시 시작한다(판정 R12).
  outbox는 job-wake가 1분 뒤 보낸다.
- 살아 있는 동의(granted): 만료·목적 종료·갱신 안내로 `lifecycle`과 `wake_at`을 채운다.
그 뒤 Running·Pending Durable 인스턴스를 모두 종료(terminate)한다. 두 시스템이 같은 문서에 타이머를 이중으로 돌리지 않게.

Cosmos는 Private Endpoint 뒤에 있으므로 이전 스크립트는 Cosmos에 닿는 곳(VNet 안)에서 돌려야 하고,
Durable HTTP API는 배포 창(`python -m ops window open`)이 열려 있어야 한다.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Protocol
from urllib.parse import quote

_ORCHESTRATOR = str(Path(__file__).resolve().parents[1] / "orchestrator")
if _ORCHESTRATOR not in sys.path:
    sys.path.append(_ORCHESTRATOR)  # journey 패키지(src/orchestrator/journey)

from journey.entry import parse_start  # noqa: E402
from journey.graph import _new_run, generation_of  # noqa: E402
from journey.models import Status, new_lifecycle, renewal_at  # noqa: E402
from ops.azcli import OpsError, Runner, subscription_runner  # noqa: E402
from ops.azdenv import get_env  # noqa: E402
from ops.window import CLOSED  # noqa: E402
from runtime.bus import Envelope  # noqa: E402

APPLICATIONS = "applications"
CONSENTS = "consents"
JOURNEY_QUEUE = "journey"
OFFICER = (Status.AWAITING_OFFICER.value, Status.ESCALATED.value)
MID_PIPELINE = tuple(s.value for s in (Status.RECEIVED, Status.CONSENT_GRANTED, Status.DATA_ASSEMBLED,
                                       Status.DATA_INCOMPLETE, Status.UNDERWRITTEN, Status.ASSESSED))
LIVE_CONSENT = "granted"
# 시작 요청 중 신청 문서에 그대로 남는 선택 필드. sla_hours·close_hours는 심사역 대기 전에는 문서에 없어 기본값으로 시작한다.
_OPTIONAL_START = ("submitted_at", "source", "run_id")
DURABLE_STATUSES = "Running,Pending"
DURABLE_PAGE = 100
TERMINATE_REASON = "cutover"
Http = Callable[[str, str, dict[str, str]], tuple[int, dict[str, str], bytes]]


class Store(Protocol):
    def without_field(self, container: str, field: str) -> list[dict[str, Any]]: ...
    def replace(self, container: str, document: dict[str, Any], etag: str | None) -> bool: ...


def _counts() -> dict[str, int]:
    return {"officer": 0, "restarted": 0, "unrestartable": 0, "consents": 0, "conflicts": 0}


def _officer_run(doc: dict[str, Any]) -> dict[str, Any]:
    sla = doc["sla"]
    # 판정 R6: SLA 상향·미결 종료 시각을 다시 계산하려고 시작 요청 값을 run에 둔다.
    run = _new_run(sla["hours"], sla["close_hours"])
    run.update(phase="officer", token="await_officer:1", wake_at=sla["deadline"],
               wake_kind="close" if sla.get("escalated") else "sla")
    return run


def _start_body(doc: dict[str, Any]) -> dict[str, Any]:
    body = {k: doc.get(k) for k in ("application_id", "applicant_id", "product_version", "currency", "language",
                                     "requested_amount_cents", "requested_tenor_months")}
    body["auto_adjust_consent"] = doc.get("auto_adjust") is not None
    body.update({k: doc[k] for k in _OPTIONAL_START if doc.get(k) is not None})
    return body


def _restart(doc: dict[str, Any], now: datetime) -> bool:
    """신청을 failed로 끝내고 재시작 start를 outbox에 넣는다. 시작 요청으로 다시 만들 수 없으면 실패로만 끝낸다."""
    at = now.isoformat()
    doc["error"] = {"stage": "cutover", "message": "Durable 전환: 처음 단계부터 다시 시작"}
    doc["status"] = Status.FAILED.value
    doc["updated_at"] = at
    doc.setdefault("timeline", []).append({"status": Status.FAILED.value, "at": at})
    body = _start_body(doc)
    app_id = doc["application_id"]
    restartable = parse_start(body) is not None
    outbox = []
    if restartable:
        # 드라이버가 재시작하며 세대를 generation_of(doc) + 1로 올린다. 보내는 쪽이 같은 세대로 MessageId를 만든다(R12).
        envelope = Envelope(JOURNEY_QUEUE, body, f"start:{app_id}~g{generation_of(doc) + 1}", session_id=app_id)
        outbox.append(envelope.to_dict())
    # phase=done이어야 드라이버가 재시작할 수 있는 실패 신청으로 본다(driver._restartable).
    doc["run"] = {"phase": "done", "outbox": outbox}
    return restartable


def _lifecycle(doc: dict[str, Any]) -> dict[str, Any]:
    lc = new_lifecycle(datetime.fromisoformat(doc["expires_at"]))
    if any(isinstance(n, dict) and n.get("kind") == "renewal" for n in doc.get("notices") or []):
        lc["reminded"] = True
    purpose_end = doc.get("purpose_end")
    if isinstance(purpose_end, dict) and purpose_end.get("delete_at"):
        # 목적 종료를 받은 동의는 갱신 안내를 보내지 않는다(consent_graph._wait와 같다).
        lc.update(delete_at=purpose_end["delete_at"], purposed=True, reminded=True)
    deadline = datetime.fromisoformat(lc["expires_at"])
    if lc["delete_at"]:
        deadline = min(deadline, datetime.fromisoformat(lc["delete_at"]))
    lc["wake_at"] = deadline.isoformat() if lc["reminded"] else renewal_at(
        datetime.fromisoformat(lc["expires_at"])).isoformat()
    return lc


def _save(store: Store, container: str, doc: dict[str, Any], counts: dict[str, int], key: str,
          dry_run: bool) -> None:
    if dry_run or store.replace(container, doc, doc.get("_etag")):
        counts[key] += 1
    else:
        counts["conflicts"] += 1


def migrate(store: Store, now: datetime, *, dry_run: bool = False) -> dict[str, int]:
    """Durable 시절 문서(`run`·`lifecycle` 없음)에 새 상태를 채운다. 다시 돌려도 이미 옮긴 문서는 건너뛴다.

    dry_run이면 바꿀 문서 수만 센다. 반환: officer·restarted·unrestartable·consents·conflicts 건수.
    """
    counts = _counts()
    for stored in store.without_field(APPLICATIONS, "run"):
        status = stored.get("status")
        doc = deepcopy(stored)
        if status in OFFICER and isinstance(doc.get("sla"), dict):
            doc["run"] = _officer_run(doc)
            _save(store, APPLICATIONS, doc, counts, "officer", dry_run)
        elif status in MID_PIPELINE:
            key = "restarted" if _restart(doc, now) else "unrestartable"
            _save(store, APPLICATIONS, doc, counts, key, dry_run)
    for stored in store.without_field(CONSENTS, "lifecycle"):
        if stored.get("status") != LIVE_CONSENT or not stored.get("expires_at"):
            continue
        doc = deepcopy(stored)
        doc["lifecycle"] = _lifecycle(doc)
        _save(store, CONSENTS, doc, counts, "consents", dry_run)
    return counts


def cosmos_store(env: dict[str, str]) -> Any:
    """운영자 자격 증명으로 연 Cosmos 저장소(journey.adapters.CosmosStore). Cosmos에 닿는 망에서만 쓸 수 있다."""
    from azure.identity import DefaultAzureCredential

    from journey.adapters import CosmosStore

    for key in ("COSMOS_ENDPOINT", "COSMOS_DATABASE"):
        if not env.get(key):
            raise OpsError(f"azd 환경에 {key}가 없습니다.")
    return CosmosStore(env["COSMOS_ENDPOINT"], env["COSMOS_DATABASE"], DefaultAzureCredential())


def urllib_http(method: str, url: str, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
    request = urllib.request.Request(url, method=method, headers=headers, data=b"" if method == "POST" else None)
    try:
        with urllib.request.urlopen(request, timeout=30) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers.items()), err.read()


def _durable_key(az: Runner, env: dict[str, str]) -> str:
    key = az(["az", "functionapp", "keys", "list", "-g", env["AZURE_RESOURCE_GROUP"], "-n",
              env["FUNCTION_APP_NAME"], "--query", "systemKeys.durabletask_extension", "-o", "tsv"]).strip()
    if not key:
        raise OpsError("Durable 시스템 키(durabletask_extension)를 찾지 못했습니다.")
    return key


def _durable_base(env: dict[str, str]) -> str:
    return f"https://{env['FUNCTION_APP_NAME']}.azurewebsites.net/runtime/webhooks/durabletask/instances"


def running_instances(env: dict[str, str], key: str, http: Http) -> list[str]:
    """Running·Pending Durable 인스턴스 ID. 페이지는 x-ms-continuation-token 헤더로 잇는다."""
    url = f"{_durable_base(env)}?runtimeStatus={DURABLE_STATUSES}&top={DURABLE_PAGE}&code={quote(key)}"
    ids: list[str] = []
    token = None
    while True:
        status, headers, body = http("GET", url, {"x-ms-continuation-token": token} if token else {})
        if status != 200:
            raise OpsError(f"Durable 인스턴스 조회 실패: HTTP {status} {body[:200]!r}")
        ids += [item["instanceId"] for item in json.loads(body or b"[]")]
        token = {k.lower(): v for k, v in headers.items()}.get("x-ms-continuation-token")
        if not token:
            return ids


def terminate(env: dict[str, str], key: str, instance_id: str, http: Http) -> bool:
    """인스턴스를 종료한다. 이미 끝났거나 없으면(404·410) False."""
    url = (f"{_durable_base(env)}/{quote(instance_id, safe='')}/terminate"
           f"?reason={TERMINATE_REASON}&code={quote(key)}")
    status, _, body = http("POST", url, {})
    if status in (404, 410):
        return False
    if status not in (200, 202):
        raise OpsError(f"Durable 종료 실패({instance_id}): HTTP {status} {body[:200]!r}")
    return True


def cutover(runner: Runner, *, dry_run: bool = False, now: datetime | None = None, store: Store | None = None,
            http: Http | None = None) -> dict[str, int]:
    """이전 스크립트(migrate) 뒤 남은 Durable 인스턴스를 종료한다. dry_run이면 바꾸지 않고 건수만 센다.

    반환: migrate 건수 + durable(Running·Pending 인스턴스 수)·terminated(종료 요청한 수).
    """
    env = get_env(runner)
    if env.get("OPERATOR_IP", CLOSED) in ("", CLOSED):
        raise OpsError("배포 창이 닫혀 있습니다. Durable API에 닿도록 `python -m ops window open`을 먼저 실행하세요.")
    az = subscription_runner(runner, env)
    http = http or urllib_http
    key = _durable_key(az, env)  # 이전 스크립트 전에 확인해 종료 단계에서 멈추지 않게 한다.
    counts = migrate(store or cosmos_store(env), now or datetime.now(UTC), dry_run=dry_run)
    instances = running_instances(env, key, http)
    counts["durable"] = len(instances)
    counts["terminated"] = 0 if dry_run else sum(terminate(env, key, i, http) for i in instances)
    return counts
