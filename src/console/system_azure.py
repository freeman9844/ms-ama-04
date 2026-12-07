"""시스템 상태(/system)의 Azure 원천 어댑터. Log Analytics·Resource Health·Cosmos를 읽기 전용으로 부른다.

azure.* 는 함수 안에서 import한다(콘솔 이미지 import 시점에는 SDK를 올리지 않는다).
호출마다 서버 제한 시간과 httpx 제한 시간(10초)을 둬서 서비스 쪽 대기가 끝난 뒤에도 작업자가 매달리지 않게 한다.
"""
import re
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from console.adapters import ALERTS, APPLICATIONS, CONSENTS, GRIEVANCES, LOANS, REAL_ONLY
from console.system_quality import QualityInputs
from console.system_service import Links, SystemHealth
from journey.models import KST

ARM = "https://management.azure.com"
ARM_SCOPE = f"{ARM}/.default"
HEALTH_API = "2024-02-01"
TIMEOUT_S = 10
MAX_PAGES = 50
_HEALTH_MARKER = re.compile(r"/providers/Microsoft\.ResourceHealth", re.IGNORECASE)
_KST_SUFFIX = "+09:00"


def _since(field: str) -> str:
    """field >= since. Cosmos는 시각 문자열을 사전순으로 비교하므로 같은 오프셋끼리 비교한다.
    대출·경보·동의·이의 시각은 오케스트레이터 시계(KST, +09:00)로, 신청 상태 전이는 오케스트레이션 시각(UTC)으로 쓴다."""
    return (f"(({field} >= @since AND ENDSWITH({field}, '{_KST_SUFFIX}')) "
            f"OR ({field} >= @since_utc AND NOT ENDSWITH({field}, '{_KST_SUFFIX}')))")


_APPLICATIONS_QUERY = (
    "SELECT c.underwriting.classification AS classification, c.assessment.review AS review, "
    "IS_OBJECT(c.assessment_run) AS has_run, "
    "(IS_DEFINED(c.assessment) AND NOT IS_NULL(c.assessment)) AS has_assessment, c.flags "
    f"FROM c WHERE {_since('c.updated_at')} AND {REAL_ONLY}"
)
# 주간 기록에는 시각이 없어 최근 기간에 갱신된 대출의 주간 기록 전체를 센다.
_LOANS_QUERY = (
    "SELECT w.watch.agent, w.watch.stage, w.watch.base_stage, w.watch.kind "
    f"FROM c JOIN w IN c.monitoring.weeks WHERE {_since('c.updated_at')} AND {REAL_ONLY}"
)
_ALERTS_QUERY = (
    "SELECT c.proposal.by AS by, c.proposal.autonomy.mode AS mode FROM c "
    f"WHERE c.kind = 'repayment_case' AND {_since('c.collections.at')} AND {REAL_ONLY}"
)
_CONSENTS_QUERY = f"SELECT VALUE n.source FROM c JOIN n IN c.notices WHERE {_since('n.at')} AND {REAL_ONLY}"
_GRIEVANCES_QUERY = f"SELECT VALUE c.reply.source FROM c WHERE {_since('c.reply.at')} AND {REAL_ONLY}"


class AzureSystemSource:
    def __init__(
        self,
        *,
        workspace_id: str,
        scope: str,
        credential: Any,
        db: Any,
        logs_client: Any | None = None,
        http: httpx.Client | None = None,
    ):
        self.workspace_id = workspace_id
        self.scope = scope
        self.credential = credential
        self.db = db
        self._logs_client = logs_client
        self._http = http or httpx.Client(timeout=TIMEOUT_S)

    def _client(self) -> Any:
        if self._logs_client is None:
            from azure.monitor.query import LogsQueryClient

            self._logs_client = LogsQueryClient(self.credential)
        return self._logs_client

    def logs(self, name: str, kql: str, timespan: timedelta) -> list[dict[str, Any]]:
        result = self._client().query_workspace(self.workspace_id, kql, timespan=timespan, server_timeout=TIMEOUT_S)
        if not str(result.status).endswith("SUCCESS"):
            raise RuntimeError(f"log query {name} did not succeed: {result.status}")
        return [dict(zip(table.columns, row, strict=False)) for table in result.tables for row in table.rows]

    def resources(self) -> list[dict[str, str]]:
        headers = {"Authorization": f"Bearer {self.credential.get_token(ARM_SCOPE).token}"}
        url: str | None = f"{ARM}{self.scope}/providers/Microsoft.ResourceHealth/availabilityStatuses?api-version={HEALTH_API}"
        found: list[dict[str, str]] = []
        pages = 0
        while url:
            pages += 1
            if pages > MAX_PAGES:
                raise RuntimeError("resource health paging did not finish")
            if not url.startswith(f"{ARM}/"):
                raise RuntimeError("resource health nextLink points outside ARM")
            response = self._http.get(url, headers=headers, timeout=TIMEOUT_S)
            response.raise_for_status()
            body = response.json()
            for item in body.get("value", []):
                rid = _HEALTH_MARKER.split(item["id"], maxsplit=1)[0]
                parts = rid.split("/providers/", 1)[-1].split("/")  # <namespace>/<type>/<name>[/<childType>/<name>...]
                found.append({
                    "id": rid,
                    "name": parts[-1],
                    "type": "/".join([parts[0], *parts[1:-1:2]]),
                    "availability": (item.get("properties") or {}).get("availabilityState", "Unknown"),
                })
            url = body.get("nextLink")
        return found

    def _query(self, container: str, query: str, since: datetime) -> list[Any]:
        return list(self.db.get_container_client(container).query_items(
            query=query,
            parameters=[{"name": "@since", "value": since.astimezone(KST).isoformat()},
                        {"name": "@since_utc", "value": since.astimezone(UTC).isoformat()}],
            enable_cross_partition_query=True,
        ))

    def cosmos_quality(self, since: datetime) -> QualityInputs:
        return QualityInputs(
            apps=self._query(APPLICATIONS, _APPLICATIONS_QUERY, since),
            ew_lines=self._query(LOANS, _LOANS_QUERY, since),
            proposals=self._query(ALERTS, _ALERTS_QUERY, since),
            notice_sources=self._query(CONSENTS, _CONSENTS_QUERY, since),
            reply_sources=self._query(GRIEVANCES, _GRIEVANCES_QUERY, since),
        )


def build_system(env: Mapping[str, str], credential: Any, db: Any) -> SystemHealth | None:
    workspace, scope = env.get("MONITOR_WORKSPACE_ID"), env.get("MONITOR_SCOPE")
    if not (workspace and scope):
        return None
    links = Links(env.get("MONITOR_APPI_ID") or None, env.get("MONITOR_WORKBOOK_ID") or None,
                  env.get("MONITOR_APIM_ID") or None)
    return SystemHealth(AzureSystemSource(workspace_id=workspace, scope=scope, credential=credential, db=db), links)
