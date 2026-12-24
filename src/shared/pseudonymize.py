"""LLM 전송 전 PII 가명처리(HMAC 토큰)와 복원.

한글은 정규식에서 단어 문자(\\w)이므로 '\\b' 대신 숫자 lookaround를 쓴다.
"""

import hashlib
import hmac
import re
from collections.abc import Callable, Mapping

_TOKEN_RE = re.compile(r"\[\[[A-Z]+_[0-9a-f]{10}\]\]")
# 잘리거나 바뀐 토큰도 잡도록 앞부분([[KIND_)만 본다.
_TOKEN_PREFIX_RE = re.compile(r"\[\[[A-Z]+_")

_DATE = r"(?:19|20)\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])(?!\d)"

_KIND_RE = re.compile(r"^[A-Z]+$")

# 순서가 중요하다: BIZNO(3-2-5)와 PHONE(3-4-4)이 ACCOUNT 패턴에도 걸리므로 먼저 처리한다.
# ACCOUNT는 ISO 날짜(YYYY-MM-DD)와 모양이 겹치므로 날짜는 제외한다(DSCR·계절성 계산에 날짜가 필요).
# 하이픈 없는 10~14자리 숫자도 계좌로 본다(8자리 날짜·금액은 남긴다).
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("BIZNO", re.compile(r"(?<!\d)\d{3}-\d{2}-\d{5}(?!\d)")),
    ("PHONE", re.compile(r"(?<!\d)01[016789]-?\d{3,4}-?\d{4}(?!\d)")),
    ("ACCOUNT", re.compile(rf"(?<!\d)(?!{_DATE})\d{{2,6}}(?:-\d{{2,8}}){{2,3}}(?!\d)")),
    ("ACCOUNT", re.compile(r"(?<!\d)\d{10,14}(?!\d)")),
)

# 심사역 자유 질문 전용 추가 패턴. 전역 _PATTERNS를 넓히면 번역 캐시 ID(마스킹 문구 해시)가 바뀌므로 따로 둔다.
# 금액·ISO 날짜·규칙 코드·버전·7자리 이하 숫자는 남기고, 이메일·구분자 있는 전화번호·10~19자리 카드/계좌형 숫자를 가린다.
# 카드/계좌형 숫자는 공백·하이픈으로만 잇는다. 점까지 이으면 2024.01.01 같은 날짜 범위와 센트 금액이 가려진다.
_FREE_TEXT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("EMAIL", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")),
    ("PHONE", re.compile(r"(?<![\d+])(?:\+82[ .-]?(?:0?1[016789]|0?[2-6]\d?)|0(?:1[016789]|2|[3-6]\d))"
                         r"[ .-]\d{3,4}[ .-]\d{4}(?!\d)")),
    ("ACCOUNT", re.compile(rf"(?<![\d.\-])(?!{_DATE})\d(?:[ -]?\d){{9,18}}(?!\d)")),
)
_DATE8 = r"(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])"
# 20240101-20241231처럼 구분자로 이은 8자리 날짜 범위는 계좌형 숫자로 보지 않는다.
_DATE8_RUN = re.compile(rf"{_DATE8}(?:[ -]+{_DATE8})+")


def _entity_regex(known_entities: Mapping[str, str]) -> re.Pattern[str] | None:
    if not known_entities:
        return None
    values = sorted(known_entities, key=len, reverse=True)
    return re.compile("|".join(re.escape(v) for v in values), re.IGNORECASE | re.ASCII)


def _sub_outside_tokens(text: str, pattern: re.Pattern[str], repl: Callable[[re.Match[str]], str]) -> str:
    """기존 토큰 내부는 건드리지 않고 나머지 구간에만 치환을 적용한다."""
    out: list[str] = []
    pos = 0
    for tok in _TOKEN_RE.finditer(text):
        out.append(pattern.sub(repl, text[pos : tok.start()]))
        out.append(tok.group(0))
        pos = tok.end()
    out.append(pattern.sub(repl, text[pos:]))
    return "".join(out)


def _strip_tokens(text: str) -> str:
    return _TOKEN_RE.sub(" ", text)


def has_token(text: str) -> bool:
    """가명 토큰([[PERSON_…]]·[[BIZNO_…]]·[[PHONE_…]]·[[ACCOUNT_…]] 등)이 들어 있는지."""
    return _TOKEN_PREFIX_RE.search(text) is not None


def tokens(text: str) -> set[str]:
    """완전한 가명 토큰의 집합. 잘리거나 바뀐 토큰은 들어가지 않는다."""
    return set(_TOKEN_RE.findall(text))


class Pseudonymizer:
    def __init__(self, key: bytes, known_entities: Mapping[str, str] | None = None) -> None:
        if len(key) < 32:
            raise ValueError("가명처리 키는 32바이트 이상이어야 한다")
        bad = sorted({kind for kind in (known_entities or {}).values() if not _KIND_RE.match(kind)})
        if bad:
            raise ValueError(f"엔티티 종류는 영문 대문자만 쓸 수 있다: {bad}")
        self._key = key
        self._entities = dict(known_entities or {})
        self._kinds = {v.casefold(): k for v, k in self._entities.items()}
        self._entity_re = _entity_regex(self._entities)
        self._mapping: dict[str, str] = {}

    def _token(self, kind: str, value: str) -> str:
        digest = hmac.new(self._key, f"{kind}:{value}".encode(), hashlib.sha256).hexdigest()[:10]
        token = f"[[{kind}_{digest}]]"
        self._mapping[token] = value
        return token

    def mask(self, text: str) -> str:
        if self._entity_re is not None:
            text = _sub_outside_tokens(
                text, self._entity_re, lambda m: self._token(self._kinds[m[0].casefold()], m[0])
            )
        for kind, pattern in _PATTERNS:
            text = _sub_outside_tokens(text, pattern, lambda m, k=kind: self._token(k, m.group(0)))
        return text

    def mask_free_text(self, text: str) -> str:
        """심사역이 직접 쓴 질문용. `mask()` 뒤 이메일·전화·카드/계좌형 숫자를 더 가린다. 사람 이름은 못 막는다."""
        text = self.mask(text)
        for kind, pattern in _FREE_TEXT_PATTERNS:
            text = _sub_outside_tokens(text, pattern, lambda m, k=kind: (
                m.group(0) if k == "ACCOUNT" and _DATE8_RUN.fullmatch(m.group(0)) else self._token(k, m.group(0))))
        return text

    def restore(self, text: str) -> str:
        return _TOKEN_RE.sub(lambda m: self._mapping.get(m.group(0), m.group(0)), text)

    @property
    def mapping(self) -> dict[str, str]:
        return dict(self._mapping)


def find_pii(text: str, known_entities: Mapping[str, str] | None = None) -> list[tuple[str, str]]:
    """유출 검사용: 토큰 바깥에 남아 있는 PII를 (KIND, 값) 목록으로 반환한다."""
    plain = _strip_tokens(text)
    found: list[tuple[str, str]] = []
    entities = dict(known_entities or {})
    entity_re = _entity_regex(entities)
    if entity_re is not None:
        kinds = {v.casefold(): k for v, k in entities.items()}
        found.extend((kinds[m[0].casefold()], m[0]) for m in entity_re.finditer(plain))
        plain = entity_re.sub(" ", plain)
    # 마스킹과 같은 우선순위로, 앞 패턴에 잡힌 구간은 지워 중복 보고를 막는다.
    for kind, pattern in _PATTERNS:
        found.extend((kind, m.group(0)) for m in pattern.finditer(plain))
        plain = pattern.sub(" ", plain)
    return found
