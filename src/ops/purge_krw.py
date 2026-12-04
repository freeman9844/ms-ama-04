"""일회성 KRW 데이터 삭제 명령: `python -m ops.purge_krw --dry-run|--execute`.

코드에는 KRW 상품이 더 이상 없지만 Cosmos DB `lending`과 Blob에는 KRW 시절 문서가 남아 있다.
이 명령은 문서를 컨테이너별 규칙으로 krw·usd·unknown으로 나누고, `--execute`일 때만 krw 문서를 지운다.
판별이 애매하면(unknown) 남긴다.

판별 규칙은 지운 `portfolio_sql(legacy=True)`의 사본으로 이 모듈 안에 둔다.
- applications·loans: 상품 태그(USD_V1 필드)가 하나도 없고 KRW 금액이 숫자이며 센트 금액이 없으면 krw.
- grievances·consents·alerts: 상품 태그가 하나도 없으면 krw. 태그가 모두 USD_V1과 같으면 usd, 그 밖은 unknown.
  태그가 없어도 USD 흔적(어느 깊이든 `*_cents` 키, 한국어가 아닌 `language`)이 있으면 unknown(남긴다).
  alerts의 `cap-` 문서(연락 상한 창)는 태그가 없으므로 항상 unknown(남긴다).
- classifications: 적요(description)에 한글이 있으면 krw, 아니면 usd.
- deletion_proofs: 이번 실행에서 krw로 판별한 동의의 consent_id면 krw, 태그가 USD이거나 USD 동의면 usd, 그 밖은 unknown.
- translations: `lang`이 없는 옛 모양만 krw(지운다). `lang`이 있는 지금 사전 번역은 usd(남긴다).
  설계 §5.3은 컨테이너 전체를 비우게 했지만(2026-11-29 실행), 이후 재실행이 새 사전 번역을 지우지 않게 바꿨다.
- Blob: krw 동의의 `consent-<id>` 컨테이너만 지운다.
- `leases` 컨테이너와 `enterprise_memory` DB는 열지도 않는다.

안전 정지: 삭제 대상에 지키는 문서(판별과 별도로 다시 검사: USD 태그가 모두 있거나 USD 흔적이 있음)가 하나라도 있으면
어떤 컨테이너도 지우지 않고 종료 코드 2를 낸다. dry-run도 같은 검사로 2를 낸다.

출력: 표준 출력에 JSON 한 줄 `{container: {"krw", "usd", "unknown", "deleted"}}`.
Blob 동의 컨테이너는 "blobs" 키로 같은 모양을 쓴다. 정지 사유는 표준 오류로 쓴다.
삭제 순서: Cosmos(consents 제외) → 동의 Blob → consents. Blob의 krw 판별은 남은 krw 동의 문서에서 오므로,
어디서 멈추든 다시 실행하면 남은 Blob을 다시 찾는다. 삭제 중 예외나 중단(Ctrl+C, SIGTERM)이 나면 그 자리에서 멈추고,
그때까지의 deleted 수와 "error"(container·id·type·message·남은 Blob 이름 blobs_pending)를 담아 출력하고 종료 코드 1을 낸다.
인증: 관리 ID(DefaultAzureCredential, AZURE_CLIENT_ID). 환경 변수 COSMOS_ENDPOINT, STORAGE_ACCOUNT_URL.
"""

import argparse
import json
import os
import re
import signal
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from shared.contracts import USD_V1

DATABASE = "lending"
BLOBS = "blobs"
RAW_PREFIX = "consent-"
CAP_PREFIX = "cap-"
EXIT_USD_IN_DELETE_SET = 2
EXIT_FAILED = 1
REQUIRED_ENV = ("AZURE_CLIENT_ID", "COSMOS_ENDPOINT", "STORAGE_ACCOUNT_URL")
_TAGS = USD_V1.model_dump()
_HANGUL = re.compile(r"[가-힣ㄱ-ㅎㅏ-ㅣ]")
# infra/resources.bicep의 파티션 키 경로.
PARTITION_KEYS = {
    "applications": "application_id",
    "loans": "loan_id",
    "grievances": "application_id",
    "consents": "consent_id",
    "alerts": "loan_id",
    "classifications": "id",
    "deletion_proofs": "consent_id",
    "translations": "owner_id",
}
# 옛 portfolio_sql(legacy=True)이 금액 필드를 함께 본 컨테이너: (KRW 금액, USD 센트 금액).
_AMOUNTS = {"applications": ("requested_amount_krw", "requested_amount_cents"), "loans": ("amount_krw", "amount_cents")}


def classify_tagged(doc: Mapping[str, Any]) -> str:
    """portfolio_sql(legacy=True)의 태그 조건: USD_V1 필드가 하나도 없으면 krw, 모두 같으면 usd.

    태그가 없어도 USD 흔적(has_usd_signal)이 있으면 krw로 보지 않는다(unknown).
    """
    if all(k not in doc for k in _TAGS):
        return "unknown" if has_usd_signal(doc) else "krw"
    if is_usd_tagged(doc):
        return "usd"
    return "unknown"


def is_usd_tagged(doc: Mapping[str, Any] | None) -> bool:
    """안전 검사용 USD 판별. 판별 함수와 따로 두어 판별이 망가져도 USD 문서를 지키게 한다."""
    return doc is not None and all(doc.get(k) == v for k, v in _TAGS.items())


def _has_cents(value: Any) -> bool:
    if isinstance(value, Mapping):
        return any((isinstance(k, str) and k.endswith("_cents")) or _has_cents(v) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(_has_cents(v) for v in value)
    return False


def _is_korean(value: Any) -> bool:
    return isinstance(value, str) and (value.strip().lower().split("-")[0] == "ko" or bool(_HANGUL.search(value)))


def has_usd_signal(doc: Mapping[str, Any]) -> bool:
    """태그와 별개인 USD 흔적: 어느 깊이든 `*_cents` 키가 있거나, `language`가 있는데 한국어가 아니다.

    product_tags는 태그 없이 오는 USD 원천 기록에 빈 태그를 돌려주므로 태그만으로는 KRW를 확정할 수 없다.
    """
    return _has_cents(doc) or ("language" in doc and not _is_korean(doc["language"]))


def is_protected(doc: Mapping[str, Any] | None) -> bool:
    """안전 검사: USD 태그가 모두 있거나 USD 흔적이 있으면 지우면 안 되는 문서다."""
    return doc is not None and (is_usd_tagged(doc) or has_usd_signal(doc))


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _classify_amounted(name: str, doc: Mapping[str, Any]) -> str:
    label = classify_tagged(doc)
    krw, cents = _AMOUNTS[name]
    if label == "krw" and not (_is_number(doc.get(krw)) and cents not in doc):
        return "unknown"
    return label


def _has_hangul(doc: Mapping[str, Any]) -> bool:
    description = doc.get("description")
    return isinstance(description, str) and bool(_HANGUL.search(description))


def translation_label(doc: Mapping[str, Any]) -> str:
    """옛 모양(`lang` 없음)이면 krw, 지금 사전 번역 모양(`lang` 있음)이면 usd."""
    return "usd" if "lang" in doc else "krw"


def translation_protected(doc: Mapping[str, Any]) -> bool:
    """안전 검사: 지금 모양 번역(`lang`·`text` 중 하나라도 있음)은 지우면 안 된다.

    `translated_at`은 옛 모양(`en`)에도 있어 판별에 쓰지 않는다.
    """
    return "lang" in doc or "text" in doc


@dataclass
class Plan:
    name: str
    docs: list[tuple[str, dict[str, Any]]] = field(default_factory=list)  # (label, doc)
    delete: list[dict[str, Any]] = field(default_factory=list)
    violations: list[str] = field(default_factory=list)

    def counts(self, deleted: int) -> dict[str, int]:
        labels = [label for label, _ in self.docs]
        return {"krw": labels.count("krw"), "usd": labels.count("usd"),
                "unknown": labels.count("unknown"), "deleted": deleted}


def _plan(name: str, docs: Iterable[dict[str, Any]], label: Callable[[dict[str, Any]], str],
          protected: Callable[[dict[str, Any]], bool]) -> Plan:
    plan = Plan(name)
    for doc in docs:
        plan.docs.append((label(doc), doc))
    plan.delete = [doc for lbl, doc in plan.docs if lbl == "krw"]
    plan.violations = [str(doc.get("id")) for doc in plan.delete if protected(doc)]
    return plan


def _consent_id(doc: Mapping[str, Any]) -> str | None:
    return doc.get("consent_id") or doc.get("id")


def build_plans(database: Any, blob_service: Any) -> tuple[list[Plan], Plan]:
    """모든 컨테이너를 읽어 판별만 한다(쓰기 없음). 삭제 순서대로 돌려준다(의존 대상인 consents는 뒤)."""
    def read(name: str) -> list[dict[str, Any]]:
        return list(database.get_container_client(name).read_all_items())

    consents = read("consents")
    consent_plan = _plan("consents", consents, classify_tagged, is_protected)
    krw_ids = {_consent_id(doc) for doc in consent_plan.delete}
    by_id = {_consent_id(doc): doc for doc in consents}

    def consent_is_usd(cid: Any) -> bool:
        return is_usd_tagged(by_id.get(cid))

    def consent_protected(cid: Any) -> bool:
        return is_protected(by_id.get(cid))

    def proof_label(doc: dict[str, Any]) -> str:
        if doc.get("consent_id") in krw_ids:
            return "krw"
        if is_usd_tagged(doc) or consent_is_usd(doc.get("consent_id")):
            return "usd"
        return "unknown"

    def alert_label(doc: dict[str, Any]) -> str:
        return "unknown" if str(doc.get("id", "")).startswith(CAP_PREFIX) else classify_tagged(doc)

    def alert_protected(doc: dict[str, Any]) -> bool:
        return is_protected(doc) or str(doc.get("id", "")).startswith(CAP_PREFIX)

    plans = [
        _plan("deletion_proofs", read("deletion_proofs"), proof_label,
              lambda d: is_protected(d) or consent_protected(d.get("consent_id"))),
        _plan("applications", read("applications"), lambda d: _classify_amounted("applications", d), is_protected),
        _plan("loans", read("loans"), lambda d: _classify_amounted("loans", d), is_protected),
        _plan("grievances", read("grievances"), classify_tagged, is_protected),
        _plan("alerts", read("alerts"), alert_label, alert_protected),
        _plan("classifications", read("classifications"),
              lambda d: "krw" if _has_hangul(d) else "usd", lambda d: not _has_hangul(d)),
        _plan("translations", read("translations"), lambda d: translation_label(d), translation_protected),
        consent_plan,
    ]

    def blob_label(doc: dict[str, Any]) -> str:
        cid = doc["consent_id"]
        return "krw" if cid in krw_ids else "usd" if consent_is_usd(cid) else "unknown"

    names = [c.name for c in blob_service.list_containers(name_starts_with=RAW_PREFIX)]
    blob_plan = _plan(BLOBS, ({"id": n, "consent_id": n[len(RAW_PREFIX):]} for n in names),
                      blob_label, lambda d: consent_protected(d["consent_id"]))
    return plans, blob_plan


class Terminated(BaseException):
    """SIGTERM을 받으면 삭제를 멈추고 진행 보고를 내도록 던진다(Container Apps Job 중지)."""


@contextmanager
def _sigterm_raises() -> Iterator[None]:
    def handler(signum: int, frame: Any) -> None:
        raise Terminated("SIGTERM")

    try:
        previous = signal.signal(signal.SIGTERM, handler)
    except ValueError:  # 주 스레드가 아니면 처리기를 못 단다
        yield
        return
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def _execute(plans: Sequence[Plan], blob_plan: Plan, database: Any, blob_service: Any,
             deleted: dict[str, int]) -> dict[str, Any] | None:
    """삭제하며 deleted에 진행 수를 쌓는다. 실패·중단(Ctrl+C, SIGTERM 포함)하면 멈추고 오류 정보를 돌려준다.

    순서: consents를 뺀 Cosmos → 동의 Blob → consents.
    - Blob의 krw 판별은 남아 있는 krw 동의 문서에서 오므로 동의 문서는 그 Blob을 지운 뒤에 지운다.
      어디서 멈추든 다시 실행하면 남은 Blob을 krw로 다시 찾는다.
    - Cosmos 쓰기 권한이 없으면 대개 첫 Cosmos 삭제에서 실패해 Blob을 지우기 전에 멈춘다.
    - consents를 마지막에 지워 다시 실행해도 같은 동의로 증명을 찾게 한다.
    """
    at: dict[str, Any] = {"container": None, "doc": {}}

    def delete_docs(plan: Plan) -> None:
        container, pk = database.get_container_client(plan.name), PARTITION_KEYS[plan.name]
        deleted[plan.name] = 0
        for doc in plan.delete:
            at.update(container=plan.name, doc=doc)
            if pk not in doc:
                print(f"{plan.name}/{doc.get('id')}: 파티션 키 {pk} 없음, 건너뜀", file=sys.stderr)
                continue
            container.delete_item(doc["id"], partition_key=doc[pk])
            deleted[plan.name] += 1

    def delete_blobs() -> None:
        deleted[BLOBS] = 0
        for doc in blob_plan.delete:
            at.update(container=BLOBS, doc=doc)
            blob_service.delete_container(doc["id"])
            deleted[BLOBS] += 1

    try:
        with _sigterm_raises():
            for plan in plans:
                if plan.name != "consents":
                    delete_docs(plan)
            delete_blobs()
            for plan in plans:
                if plan.name == "consents":
                    delete_docs(plan)
    except BaseException as e:  # noqa: BLE001 - 중단도 진행 수와 함께 보고하고 멈춘다
        done = deleted.get(BLOBS, 0)
        return {"container": at["container"], "id": at["doc"].get("id"), "type": type(e).__name__,
                "message": str(e)[:300], "blobs_pending": [d["id"] for d in blob_plan.delete[done:]]}
    return None


def purge(database: Any, blob_service: Any, *, execute: bool) -> tuple[int, dict[str, Any]]:
    plans, blob_plan = build_plans(database, blob_service)
    violations = [(p.name, v) for p in [*plans, blob_plan] for v in p.violations]
    for name, doc_id in violations:
        print(f"USD 문서가 삭제 대상에 있음: {name}/{doc_id}", file=sys.stderr)
    deleted: dict[str, int] = {}
    error = _execute(plans, blob_plan, database, blob_service, deleted) if execute and not violations else None
    report: dict[str, Any] = {p.name: p.counts(deleted.get(p.name, 0)) for p in sorted(plans, key=_order)}
    report[BLOBS] = blob_plan.counts(deleted.get(BLOBS, 0))
    if error:
        report["error"] = error
        return EXIT_FAILED, report
    return (EXIT_USD_IN_DELETE_SET if violations else 0), report


def _order(plan: Plan) -> int:
    return list(PARTITION_KEYS).index(plan.name)


def connect(env: Mapping[str, str]) -> tuple[Any, Any]:
    """관리 ID로 Cosmos DB와 Blob에 접속한다. 키는 쓰지 않는다(Cosmos 로컬 인증 꺼짐)."""
    if missing := [k for k in REQUIRED_ENV if not env.get(k)]:
        raise SystemExit(f"환경 변수 없음: {', '.join(missing)}")
    from azure.cosmos import CosmosClient
    from azure.identity import DefaultAzureCredential
    from azure.storage.blob import BlobServiceClient

    credential = DefaultAzureCredential(managed_identity_client_id=env["AZURE_CLIENT_ID"])
    database = CosmosClient(env["COSMOS_ENDPOINT"], credential=credential).get_database_client(DATABASE)
    return database, BlobServiceClient(env["STORAGE_ACCOUNT_URL"], credential=credential)


def main(argv: Sequence[str] | None = None, *, env: Mapping[str, str] | None = None,
         connect: Callable[[Mapping[str, str]], tuple[Any, Any]] = connect) -> int:
    parser = argparse.ArgumentParser(prog="python -m ops.purge_krw", description="KRW 시절 문서 일회성 삭제")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="판별 수만 출력한다(쓰기 없음)")
    mode.add_argument("--execute", action="store_true", help="krw 문서와 옛 모양 translations를 지운다")
    args = parser.parse_args(argv)
    env = os.environ if env is None else env
    database, blob_service = connect(env)
    code, report = purge(database, blob_service, execute=args.execute)
    print(json.dumps(report, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
