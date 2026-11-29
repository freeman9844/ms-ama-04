"""화면 언어로 데이터 문구 번역.

화면 문구(_())와 달리 데이터(셀러 상호·정책 사유·에이전트 의견·차주 문구)는 한국어로도 영어로도 저장된다.
문구마다 원문 언어를 판별(shared.lang.detect_lang)하고, 화면 언어(i18n.current())와 다를 때만 두 단계로 옮긴다.
1) 화면 언어 카탈로그(locales/<언어>/*.json, 영어 → 그 언어)에 원문이 그대로 있으면 그 번역을 쓴다. 화면 문구의 원문
   언어(영어) 화면은 카탈로그가 없으므로 바로 2)로 간다.
2) 없으면 번역 에이전트(agents.translator)로 기계 번역한다. 페이지는 원문으로 먼저 그리고, 브라우저(static/mt.js)가
   /i18n/translate로 한 번에 받아 바꾼다. 결과는 (대상 언어, 문구)별로 프로세스 메모리에 캐시해 다음 렌더부터는 서버가
   바로 그린다. 대상 언어는 언제나 서버가 정한 화면 언어이고 브라우저 티켓에 묶인다.
원문이 근거·감사 기준이다. 기계 번역은 항상 표시(mt-done, 원문 툴팁)하고, 차주에게 가는 문구는 원문을 지우지 않는다.
"""

import contextlib
import contextvars
import hashlib
import hmac
import json
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import Any

from markupsafe import Markup

from agents.data_assembly import case_entities
from agents.pretranslate import BATCH_CHARS, BATCH_ITEMS, RawScope, batches, tokens_kept, translation_id  # noqa: F401 - 배치 상수 재수출
from console import i18n
from shared.lang import detect_lang, needs_translation
from shared.pseudonymize import Pseudonymizer, tokens

MAX_ITEMS = 80
MAX_CHARS = 2000
MAX_TOTAL_CHARS = 30000  # 한글 3바이트 기준으로 본문 상한(app.MAX_CHAT_BYTES 128KB) 안에 들어간다
CACHE_SIZE = 5000
# 오케스트레이터가 미리 저장한 번역(Cosmos translations)의 대상 언어.
STORED_TARGET = "en"


def catalog(text: str, lang: str | None = None) -> str | None:
    """원문 그대로(앞뒤 공백 무시) 화면 언어 카탈로그에 있으면 그 번역. 원문 언어(영어) 화면은 카탈로그가 없다."""
    lang = lang or i18n.current()
    return i18n.CATALOGS.get(lang, {}).get(text.strip()) if lang != i18n.SOURCE else None


def data(text: Any) -> Any:
    """결정론 번역만: 카탈로그에 있으면 그 번역, 없으면 원문. 차트 라벨처럼 지연 번역을 붙일 수 없는 곳에 쓴다."""
    if not needs_translation(text, i18n.current()):
        return text
    return catalog(text) or text


def data_label(text: Any) -> Any:
    """'상호 · 채널·채널 · 업종'처럼 가운뎃점으로 이어 붙인 데이터 라벨을 조각마다 옮긴다."""
    if not needs_translation(text, i18n.current()):
        return text
    return " · ".join(catalog(part) or "·".join(str(data(p)) for p in part.split("·")) for part in text.split(" · "))


class TranslationCache:
    def __init__(self, size: int = CACHE_SIZE) -> None:
        self._size = size
        self._items: OrderedDict[str, str] = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def key(target: str, text: str) -> str:
        return hashlib.sha256(f"{target}\n{text}".encode("utf-8")).hexdigest()

    def get(self, target: str, text: str) -> str | None:
        k = self.key(target, text)
        with self._lock:
            value = self._items.get(k)
            if value is not None:
                self._items.move_to_end(k)
            return value

    def put(self, target: str, text: str, value: str) -> None:
        k = self.key(target, text)
        with self._lock:
            self._items[k] = value
            self._items.move_to_end(k)
            while len(self._items) > self._size:
                self._items.popitem(last=False)


class MachineTranslation:
    """agent.translate(texts, source, target) -> 결과(.translations, .input_tokens, .output_tokens)를 감싼 캐시."""

    def __init__(self, agent: Any, cache: TranslationCache | None = None) -> None:
        self._agent = agent
        self.cache = cache or TranslationCache()

    def lookup(self, masked: str, target: str) -> str | None:
        """키는 대상 언어와 가명처리한 문구(번역 에이전트에 보낸 것과 같다)."""
        return self.cache.get(target, masked)

    def translate_authorized(self, texts: Sequence[str], target: str,
                             allowed: Callable[[], bool]) -> tuple[list[str], int, int]:
        translations, inputs, outputs = [], 0, 0
        for batch in batches(texts):
            if not allowed():
                translations.extend([""] * len(batch))
                continue
            values, used_in, used_out = self.translate(batch, target)
            translations.extend(values)
            inputs += used_in
            outputs += used_out
        return translations, inputs, outputs

    def translate(self, texts: Sequence[str], target: str) -> tuple[list[str], int, int]:
        """가명처리한 문구 순서대로 대상 언어 번역. (번역, 입력 토큰, 출력 토큰).

        원문 언어가 대상 언어와 다르고 카탈로그·캐시에 없는 문구만 에이전트로 보낸다. 문구마다 detect_lang으로
        원문 언어를 정해 언어별로 묶고, 한 배치에는 한 원문 언어만 넣는다. 토큰이 빠지거나 바뀐 결과는 캐시하지 않고
        그 항목에 ""를 돌려준다(호출자는 번역 없음으로 보고 원문을 둔다).
        """
        by_source: dict[str, list[str]] = {}
        for t in dict.fromkeys(texts):
            source = detect_lang(t)
            if source is None or source == target or catalog(t, target) or self.cache.get(target, t) is not None:
                continue
            by_source.setdefault(source, []).append(t)
        tokens_in = tokens_out = 0
        rejected: set[str] = set()
        for source, group in by_source.items():
            for batch in batches(group):
                result = self._agent.translate(batch, source, target)
                tokens_in += result.input_tokens
                tokens_out += result.output_tokens
                for src, dst in zip(batch, result.translations, strict=True):
                    if not dst:
                        continue
                    if tokens_kept(src, dst):
                        self.cache.put(target, src, dst)
                    else:
                        rejected.add(src)
        out = [
            t if not needs_translation(t, target)
            else (catalog(t, target) or self.cache.get(target, t) or ("" if t in rejected else t))
            for t in texts
        ]
        return out, tokens_in, tokens_out


def validate_texts(body: Any) -> list[str] | None:
    texts = body.get("texts") if isinstance(body, dict) else None
    if not isinstance(texts, list) or not texts or len(texts) > MAX_ITEMS:
        return None
    if not all(isinstance(t, str) and 0 < len(t) <= MAX_CHARS for t in texts):
        return None
    if sum(len(t) for t in texts) > MAX_TOTAL_CHARS:
        return None
    return texts


class PageTexts:
    """한 화면의 문구를 가명처리하고 저장된 번역을 찾는다.

    masker는 그 화면이 다루는 신청의 엔티티를 아는 가명처리기다. 번역 표시는 원문에서 평문으로 보이던 값만
    복원한다(마스킹으로 새로 생긴 토큰). 이미 토큰으로 보이던 문구(감사자 화면)는 토큰 그대로 둔다.
    """

    def __init__(self, masker: Pseudonymizer, stored: Mapping[str, str] | None = None, allow_pending: bool = True) -> None:
        self._masker = masker
        self._stored = stored or {}
        self.owner_translations: dict[str, dict[str, str]] = {}
        # False면 원천을 못 읽은 화면: 저장 번역·카탈로그만 쓰고 새 번역 대기(data-mt)는 내지 않는다.
        self.allow_pending = allow_pending
        self.scope: RawScope = ()
        self.requested: set[str] = set()

    @classmethod
    def for_case(cls, key: bytes, profile: Any, transactions: Sequence[Any], stored: Mapping[str, str] | None = None):
        return cls(Pseudonymizer(key, case_entities(profile, transactions)), stored)

    @classmethod
    def merged(cls, key: bytes, cases: Iterable[tuple[Any, Sequence[Any]]], stored: Mapping[str, str] | None = None,
               allow_pending: bool = True):
        """여러 신청이 한 화면에 섞일 때: 엔티티의 합집합."""
        entities: dict[str, str] = {}
        for profile, transactions in cases:
            entities.update(case_entities(profile, transactions))
        return cls(Pseudonymizer(key, entities), stored, allow_pending)

    def masked(self, text: str) -> str:
        return self._masker.mask(text)

    def _fresh(self, text: str, masked: str) -> dict[str, str]:
        """text에는 없고 마스킹으로 새로 생긴 토큰 → 원래 값."""
        mapping = self._masker.mapping
        return {t: mapping[t] for t in tokens(masked) - tokens(text) if t in mapping}

    def show(self, text: str, translated: str) -> str:
        fresh = self._fresh(text, self.masked(text))
        for token, value in fresh.items():
            translated = translated.replace(token, catalog(value) or value)
        return translated

    def stored(self, text: str, target: str, owner: str | None = None) -> str | None:
        """저장 번역. 지금 저장 문서는 모두 영어 번역이라 대상 언어가 STORED_TARGET일 때만 찾는다."""
        if target != STORED_TARGET:
            return None
        masked = self.masked(text)
        store = self._stored if owner is None else self.owner_translations.get(owner, {})
        value = store.get(translation_id(masked))
        if not value or not tokens_kept(masked, value):
            return None
        return self.show(text, value)

    def pending_attrs(self, text: str) -> Markup:
        masked = self.masked(text)
        self.requested.add(masked)
        attrs = Markup('data-mt="{}"').format(masked)
        visible = self._fresh(text, masked)
        if visible:
            attrs += Markup(' data-mt-restore="{}"').format(json.dumps(visible, ensure_ascii=False))
        return attrs


_page: contextvars.ContextVar[PageTexts | None] = contextvars.ContextVar("console_page_texts", default=None)


def current_page() -> PageTexts | None:
    return _page.get()


@contextlib.contextmanager
def page_scope(page: PageTexts) -> Iterator[None]:
    token = _page.set(page)
    try:
        yield
    finally:
        _page.reset(token)


def _cached(text: str, page: PageTexts, translator: MachineTranslation | None, owner: str | None,
            target: str) -> str | None:
    """저장 번역 → 이 프로세스의 기계 번역 캐시(키는 대상 언어와 마스킹 문구) 순."""
    stored = page.stored(text, target, owner)
    if stored:
        return stored
    cached = translator.lookup(page.masked(text), target) if translator and page.allow_pending else None
    return page.show(text, cached) if cached else None


def _mark(text: str, mode: str, translator: MachineTranslation | None, key: bytes, owner: str | None) -> Markup | str:
    target = i18n.current()
    if not needs_translation(text, target):
        return text
    fixed = catalog(text, target)
    if mode == "ref":
        # 차주에게 가는 문구: 원문(실제 발송 문구)을 두고 화면 언어 번역을 아래에 덧붙인다.
        if fixed:
            return Markup('{}<span class="mt-ref">{}</span>').format(text, fixed)
        page = current_page() or PageTexts(Pseudonymizer(key))
        cached = _cached(text, page, translator, owner, target)
        if cached:
            return Markup('{}<span class="mt-ref mt-done">{}</span>').format(text, cached)
        if translator and page.allow_pending:
            return Markup('{}<span class="mt-ref" {}></span>').format(text, page.pending_attrs(text))
        return text
    if fixed:
        return fixed
    page = current_page() or PageTexts(Pseudonymizer(key))
    cached = _cached(text, page, translator, owner, target)
    if cached:
        return Markup('<span class="mt mt-done" title="{}">{}</span>').format(i18n.gettext("Machine translation · original: %(t)s", t=text), cached)
    if translator is None or not page.allow_pending:
        return text
    return Markup('<span class="mt" {}>{}</span>').format(page.pending_attrs(text), text)


def mt_filters(translator: MachineTranslation | None, key: bytes) -> dict[str, Any]:
    return {
        "mt": lambda text, owner=None: _mark(text, "inline", translator, key, owner) if isinstance(text, str) else text,
        "mt_ref": lambda text, owner=None: _mark(text, "ref", translator, key, owner) if isinstance(text, str) else text,
        "dt": data,
        "dl": data_label,
    }


def mt_ticket(key: bytes, user_id: str, scope: RawScope, masked: str, lang: str) -> str:
    """브라우저 번역 허가. 사용자·원천 범위·문구·대상 언어(그 화면의 언어)에 묶는다."""
    message = json.dumps(["console-mt-v2", user_id, scope, masked, lang], separators=(",", ":"))
    return hmac.new(key, message.encode(), hashlib.sha256).hexdigest()


def verified_scope(key: bytes, user_id: str, body: dict[str, Any], texts: list[str], lang: str) -> RawScope:
    scope, tickets = body.get("scope"), body.get("tickets")
    if not isinstance(scope, list) or not isinstance(tickets, list) or len(tickets) != len(texts):
        return ()
    if not all(isinstance(pair, list) and len(pair) == 2 and all(isinstance(s, str) for s in pair) for pair in scope):
        return ()
    refs = tuple((cid, name) for cid, name in scope)
    for text, ticket in zip(texts, tickets, strict=True):
        if not isinstance(ticket, str) or not ticket.isascii() or not hmac.compare_digest(
            mt_ticket(key, user_id, refs, text, lang), ticket
        ):
            return ()
    return refs
