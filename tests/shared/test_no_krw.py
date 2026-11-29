"""KRW 상품이 src/로 돌아오지 않게 막는 가드."""

import re
from pathlib import Path

import pytest

from shared.contracts import USD_V1
from shared.product_context import require_product

SRC = Path(__file__).resolve().parents[2] / "src"
SUFFIXES = {".py", ".html", ".js", ".yaml", ".json"}
FORBIDDEN = re.compile(r"_krw\b|/legacy\b|\blegacy=|rulesets/v[1-4]\.yaml|\bKRW\b")
# 파일 이름 허용: 한국 영업일 달력(USD도 쓴다)과 Task 17의 일회성 KRW 삭제 명령(KRW 필드 이름을 불러야 한다).
ALLOWED_FILES = {"shared/krcalendar.py", "ops/purge_krw.py"}
# 줄 허용: USD 문구에서 다른 통화를 거부하는 정규식.
ALLOWED_LINES = {("agents/usd_language.py", "_OTHER = re.compile(")}
# 상품이 아닌 통화: Azure 청구 통화(원화 청구서 환산)와 파일럿 현지 인건비 입력.
NON_PRODUCT_FILES = {"ops/costs.py", "opsmetrics/pilot.py", "opsmetrics/officer_pilot.py"}


def _allowed_line(rel: str, line: str) -> bool:
    return any(rel == path and line.lstrip().startswith(start) for path, start in ALLOWED_LINES)


def test_src_has_no_krw_product():
    hits = []
    for path in sorted(SRC.rglob("*")):
        if not path.is_file() or path.suffix not in SUFFIXES or "__pycache__" in path.parts:
            continue
        rel = path.relative_to(SRC).as_posix()
        if rel in ALLOWED_FILES or rel in NON_PRODUCT_FILES:
            continue
        if FORBIDDEN.search(rel):
            hits.append(rel)
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if FORBIDDEN.search(line) and not _allowed_line(rel, line):
                hits.append(f"{rel}:{number}: {line.strip()}")
    assert hits == []


@pytest.mark.parametrize("record", [{}, {**USD_V1.model_dump(), "x_krw": 1}])
def test_require_product_rejects_records_outside_usd(record):
    with pytest.raises(ValueError, match="Not a USD record"):
        require_product(record)


def test_require_product_returns_usd_product():
    assert require_product({**USD_V1.model_dump(), "amount_cents": 1}) == USD_V1
