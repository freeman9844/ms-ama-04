"""모델 단가(USD/1M 토큰). 저장소·평가 이미지·console 이미지 모두 `<root>/evals/prices.json`에 있다."""

import json
from pathlib import Path
from typing import Any

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "evals" / "prices.json"


def read_price_file(path: Path | None = None) -> dict[str, Any]:
    """원본 그대로(`_source` 같은 메타 키 포함). 평가 리포트가 단가 출처를 쓴다."""
    return json.loads((path or DEFAULT_PATH).read_text(encoding="utf-8"))


def load_prices(path: Path | None = None) -> dict[str, dict[str, Any]]:
    return {k: v for k, v in read_price_file(path).items() if isinstance(v, dict)}
