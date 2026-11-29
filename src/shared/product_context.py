"""Select the native record contract, never the UI locale or a model-provided unit."""
from collections.abc import Iterable, Mapping
from typing import Any

from pydantic import ValidationError

from shared.contracts import UsdProduct

# USD 기록에 섞이면 안 되는 옛 통화 단위 접미사.
_FOREIGN_UNITS = frozenset({"krw"})


def has_foreign_money(keys: Iterable[Any]) -> bool:
    """키 가운데 USD 센트가 아닌 옛 통화 단위 금액 필드가 있는가."""
    return any(isinstance(k, str) and "_" in k and k.rpartition("_")[2] in _FOREIGN_UNITS for k in keys)


def require_product(record: Mapping[str, Any]) -> UsdProduct:
    """USD 계약 태그가 모두 있고 다른 통화 금액 필드가 없는 기록만 받는다."""
    if has_foreign_money(record):
        raise ValueError("Not a USD record")
    try:
        return UsdProduct.model_validate({k: record[k] for k in UsdProduct.model_fields if k in record})
    except ValidationError:
        raise ValueError("Not a USD record") from None


def product_tags(record: Mapping[str, Any]) -> dict[str, Any]:
    """명령·타이머처럼 태그 없이 오는 메시지는 빈 태그. 태그나 다른 통화 금액이 있으면 USD여야 한다."""
    if has_foreign_money(record) or UsdProduct.model_fields.keys() & record.keys():
        return require_product(record).model_dump()
    return {}


def is_usd(record: Mapping[str, Any] | None) -> bool:
    """거부 분기(404, 무효 처리)를 위한 판별. USD 기록이 아니면 False."""
    if record is None:
        return False
    try:
        require_product(record)
    except ValueError:
        return False
    return True


def validate_usd_evidence(value: Any) -> None:
    """Nested evidence inherits product; explicit tags and monetary fields cannot contradict it."""
    if isinstance(value, Mapping):
        if any(k in value for k in UsdProduct.model_fields):
            require_product(value)
        for k, v in value.items():
            if has_foreign_money((k,)) or (isinstance(k, str) and k.endswith("_cents") and v is not None and type(v) is not int):
                raise ValueError("Invalid monetary unit in USD evidence")
            validate_usd_evidence(v)
    elif isinstance(value, (tuple, list)):
        for item in value:
            validate_usd_evidence(item)
