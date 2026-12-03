"""상환 일정 자동 조정 사전 동의(신청 때 선택). 대출 문서 최상위 `auto_adjust`에 기록한다."""

from collections.abc import Mapping
from typing import Any, Literal

AUTO_ADJUST_TERMS_VERSION = "aa-v1"


def consent_record(at: str) -> dict[str, Any]:
    """신청 때 동의한 기록. 끄면 withdrawn_at에 시각을 남긴다."""
    return {"consented": True, "terms_version": AUTO_ADJUST_TERMS_VERSION, "consented_at": at, "withdrawn_at": None}


def auto_adjust_state(doc: Mapping[str, Any] | None) -> Literal["on", "off", "none"]:
    """동의 후 끄지 않았으면 on, 끈 뒤면 off, 동의 기록이 없으면(옛 대출 포함) none."""
    record = (doc or {}).get("auto_adjust")
    if not isinstance(record, Mapping) or record.get("consented") is not True:
        return "none"
    return "off" if record.get("withdrawn_at") else "on"
