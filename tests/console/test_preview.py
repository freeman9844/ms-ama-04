import pytest
from fastapi.testclient import TestClient

from console.app import create_app
from consolepreview.fixtures import build_deps
from shared.product_context import is_usd


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app(build_deps()), follow_redirects=False, cookies={"ama_locale_v2": "ko"})


@pytest.mark.parametrize("path", [
    "/",
    "/applications/rows",
    "/applications/app-20261103-p01",
    "/applications/app-20261103-p06",
    "/loans",
    "/loans/app-20261103-p03",
    "/loans/app-20261103-p04",
    "/loans/app-20261103-p11",
    "/ops",
    "/grievances",
    "/borrower",
])
def test_preview_pages_open(client, path):
    assert client.get(path).status_code == 200


def test_offline_english_opinion_explains_evidence_and_next_check(client):
    html = client.get("/applications/app-20261103-p01?lang=en").text
    opinion = html.split('<section id="tab-opinion"', 1)[1].split('id="tab-evidence"', 1)[0]
    assert "cash buffer" in opinion.lower()
    assert "Compare settlement statements with bank deposits." in opinion
    assert "정산 명세와 계좌 입금을 대조하세요." not in opinion


def test_preview_opinion_shows_approval_score(client):
    html = client.get("/applications/app-20261103-p01?lang=ko").text
    opinion = html.split('<section id="tab-opinion"', 1)[1].split('id="tab-evidence"', 1)[0]
    assert "승인 가능성 점수" in opinion and " / 100" in opinion and "사용 토큰" not in opinion


def _krw_keys(value, path=""):
    if isinstance(value, dict):
        return [k for key, v in value.items() for k in ([f"{path}.{key}"] if str(key).endswith("_krw") else [])
                + _krw_keys(v, f"{path}.{key}")]
    if isinstance(value, list):
        return [k for i, v in enumerate(value) for k in _krw_keys(v, f"{path}[{i}]")]
    return []


def test_every_preview_document_is_usd():
    deps = build_deps()
    docs = [*deps.store.docs.values(), *deps.monitoring.loans.values(), *deps.monitoring.alerts,
            *(d for run in deps.ops.data.values() for d in run)]
    assert [d.get("id") or d.get("application_id") for d in docs if not is_usd(d)] == []
    assert _krw_keys(docs) == []
