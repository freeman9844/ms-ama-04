"""자유 문구의 원문 언어 판별.

데이터(사유·의견·차주 문구)는 한국어로도 영어로도 저장된다. 화면 언어와 원문 언어가 다를 때만 번역한다.
판별은 문자 종류로만 한다: 한글이 있으면 한국어, 2글자 이상 알파벳 단어가 있으면 영어, 숫자·코드·기호만이면 판별하지 않는다(None).
가명 토큰([[BIZNAME_…]])의 알파벳은 단어로 세지 않도록 판별 전에 지운다.
"""

import re

from shared.pseudonymize import _TOKEN_RE as _TOKEN

_HANGUL = re.compile(r"[가-힣]")
_LATIN_WORD = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{2,}(?![A-Za-z0-9])")


def detect_lang(text: object) -> str | None:
    if not isinstance(text, str):
        return None
    text = _TOKEN.sub(" ", text)
    if _HANGUL.search(text):
        return "ko"
    if _LATIN_WORD.search(text):
        return "en"
    return None


def needs_translation(text: object, target: str) -> bool:
    """원문 언어를 알고, 그 언어가 대상 언어와 다를 때만 True."""
    return detect_lang(text) not in (None, target)
