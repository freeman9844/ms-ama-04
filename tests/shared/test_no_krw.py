"""KRW 상품이 src/로 돌아오지 않게 막는 가드."""

import re
from pathlib import Path

import pytest

from shared.contracts import USD_V1
from shared.product_context import require_product

SRC = Path(__file__).resolve().parents[2] / "src"
SUFFIXES = {".py", ".html", ".js", ".yaml", ".json"}
FORBIDDEN = re.compile(r"_krw\b|/legacy\b|\blegacy=|rulesets/v[1-4]\.yaml|\bKRW\b", re.IGNORECASE)
# 파일 이름 허용: 한국 영업일 달력(USD도 쓴다)과 Task 17의 일회성 KRW 삭제 명령(KRW 필드 이름을 불러야 한다).
ALLOWED_FILES = {"shared/krcalendar.py", "ops/purge_krw.py"}
# 줄 허용(경로, 앞뒤 공백을 뺀 줄 전체). 새 KRW 토큰은 같은 파일에서도 실패한다.
ALLOWED_LINES = {
    # 통화 탐지기: USD 문구에서 다른 통화를 거부하거나 금액 제안을 잡는 정규식, 옛 통화 금액 키 판별.
    ("agents/usd_language.py",
     '_OTHER = re.compile(r"[₩€£¥₹가-힣ㄱ-ㅎㅏ-ㅣ]|\\b(?:krw|won|eur|gbp|cad|aud|nzd|sgd|hkd|jpy|cny|inr|"'),
    ("agents/officer_facts.py",
     '_MONEY = re.compile(r"(?:[₩$]|\\b(?:krw|usd)\\b|\\d[\\d,.]*\\s*(?:[억만천백]*\\s*원|million|thousand|[mk]\\b)|"'),
    ("shared/amount_advice.py",
     '_MONEY = rf"(?:(?:[₩$]|KRW|USD)\\s*{_NUMBER}|{_NUMBER}\\s*(?:억|천만|백만|만|천|million|thousand|[mk])?\\s*(?:원|won|krw|dollars?))"'),
    ("shared/product_context.py", '_FOREIGN_UNITS = frozenset({"krw"})'),
    # 운영 통화(상품이 아니다): Azure 청구 통화와 파일럿 현지 비용 단위. 파일마다 이름 붙은 상수 하나.
    ("ops/costs.py", 'BILLING_CURRENCY = "KRW"'),
    ("opsmetrics/pilot.py", 'COST_UNIT = "krw"'),
}


def _src_files():
    for path in sorted(SRC.rglob("*")):
        if path.is_file() and path.suffix in SUFFIXES and "__pycache__" not in path.parts:
            yield path.relative_to(SRC).as_posix(), path


def test_src_has_no_krw_product():
    hits = []
    for rel, path in _src_files():
        if rel in ALLOWED_FILES:
            continue
        if FORBIDDEN.search(rel):
            hits.append(rel)
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if FORBIDDEN.search(line) and (rel, line.strip()) not in ALLOWED_LINES:
                hits.append(f"{rel}:{number}: {line.strip()}")
    assert hits == []


def test_line_allowlist_has_no_stale_entries():
    lines = {(rel, line.strip()) for rel, path in _src_files() for line in path.read_text(encoding="utf-8").splitlines()}
    assert {entry for entry in ALLOWED_LINES if entry not in lines or not FORBIDDEN.search(entry[1])} == set()


@pytest.mark.parametrize("record", [{}, {**USD_V1.model_dump(), "x_krw": 1}])
def test_require_product_rejects_records_outside_usd(record):
    with pytest.raises(ValueError, match="Not a USD record"):
        require_product(record)


def test_require_product_returns_usd_product():
    assert require_product({**USD_V1.model_dump(), "amount_cents": 1}) == USD_V1
