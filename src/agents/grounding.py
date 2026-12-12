"""주장 문장 속 숫자와 인용 근거 값의 대조(결정적). Underwriting·Early-Warning이 같이 쓴다."""

import re
from collections.abc import Sequence
from decimal import Decimal

from agents.evidence import NumericEvidence

TOLERANCE = 0.02
_STRIP = (
    re.compile(r"\[\[[A-Z]+_[0-9a-f]+\]\]"),
    re.compile(r"[MSPWBF]:[A-Za-z0-9_.:-]+"),
    re.compile(r"\d{4}-\d{2}(?:-\d{2})?"),
    re.compile(r"\bR\d{3}\b"),
    re.compile(r"(?<![\d.])(?:19|20)\d{2}\s*년"),
)
_NUMBER = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(억|천만|백만|만|천)?\s*(%|퍼센트)?")
_SIGNED_NUMBER = re.compile(
    r"(?:(?P<sign>[+-])\s*)?(?P<number>\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)"
    r"(?:[\s‑-]*(?:"
    r"(?P<pp>%p\b|pp\b|percentage\s+points?\b)|(?P<ratio>%)"
    r"|(?P<multiple>(?:x|fold|times)\b|×)"
    r"|(?P<months>months?|mos?|mths?)\b"
    r"|(?P<days>(?:(?:business|calendar|working)\s+)?days?|d)\b"
    r"|(?P<count>counts?|reviews?|transactions?|deposits?|settlements?|payments?|repayments?|"
    r"payouts?|orders?|loans?|cases?|items?|entries|entry|overrides?)\b"
    r"|(?P<unsupported>％|(?:per[\s‑-]*cent(?:age)?s?|pct|p\.c|years?|yrs?|weeks?|wks?|"
    r"quarters?|qtrs?|hours?|hrs?|bps?|basis[\s‑-]+points?|"
    r"k|m|mm|mn|b|bn|t|hundreds?|thousands?|millions?|billions?|trillions?)\b)"
    r"))?", re.I
)
_UNITS = {"억": 1e8, "천만": 1e7, "백만": 1e6, "만": 1e4, "천": 1e3}


def _strip_references(text: str) -> str:
    for pattern in _STRIP:
        text = pattern.sub(" ", text)
    return text


def numbers(text: str, *, include_small: bool = False) -> list[tuple[str, float]]:
    """문장 속 검증 대상 숫자. 근거 ID·날짜·사유 코드·연도와 단위 없는 100 미만 정수는 뺀다."""
    out = []
    for m in _NUMBER.finditer(_strip_references(text)):
        raw, unit, pct = m.group(1), m.group(2), m.group(3)
        try:
            value = float(raw.replace(",", "")) * _UNITS.get(unit or "", 1)
        except ValueError:
            continue
        if not include_small and not unit and not pct and "." not in raw and value < 100:
            continue
        out.append((m.group(0).strip(), value))
    return out


def close(a: float, b: float) -> bool:
    return abs(a - b) <= max(abs(b) * TOLERANCE, 0.005)


def matches(value: float, cited: Sequence[float]) -> bool:
    return any(close(value, v) or close(value, v * 100) or close(value, abs(v)) for v in cited)


def ungrounded(text: str, cited: Sequence[float], *, include_small: bool = False) -> list[str]:
    return [raw for raw, value in numbers(text, include_small=include_small) if not matches(value, cited)]


def matches_evidence(value: Decimal | float, evidence: NumericEvidence, unit: str | None = None) -> bool:
    """심사 전용. 표시 단위에서 오차를 적용하고, 0과 정수는 정확히 비교한다."""
    if unit is not None and unit != evidence.unit:
        return False
    observed = Decimal(str(evidence.value))
    if unit == "ratio":
        observed *= 100
    if not isinstance(value, Decimal):
        value = Decimal(str(value))
    if not value.is_finite() or not observed.is_finite():
        return False
    if evidence.exact or not observed or not value:
        return value == observed
    return (value < 0) == (observed < 0) and abs(value - observed) <= max(
        abs(observed) * Decimal(str(TOLERANCE)), Decimal("0.005")
    )


def ungrounded_typed(text: str, cited: Sequence[NumericEvidence]) -> list[str]:
    errors = []
    numeric = [e for e in cited if e.unit != "cents"]
    unitless = [e for e in numeric if e.unit not in ("months", "days")]
    for match in _SIGNED_NUMBER.finditer(_strip_references(text.replace("−", "-"))):
        value = Decimal((match["sign"] or "") + match["number"].replace(",", ""))
        unit = None if match.lastgroup == "number" else match.lastgroup
        candidates = numeric if unit else unitless
        if not any(matches_evidence(value, e, unit) for e in candidates):
            errors.append(match[0])
    return errors
