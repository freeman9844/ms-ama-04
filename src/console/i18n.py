"""화면 문구 언어 전환.

영어 원문이 곧 메시지 키다. 다른 언어는 locales/<언어>/*.json(영어 원문 → 번역)에서 찾고, 없으면 원문을 그대로 쓴다.
지원 언어는 영어와 locales/ 아래 폴더이고, 언어 이름은 locales/languages.json에 둔다.
언어는 명시적 선택 → 버전별 선택 쿠키 → 영어 순으로 정한다.
값을 끼워 넣는 문구는 Jinja newstyle gettext와 같은 %(name)s 형식을 쓴다(리터럴 %는 %%).
LLM 출력·고객 발송 문구·저장된 데이터는 여기서 번역하지 않는다(console.translate: 데이터 카탈로그 + 기계 번역).
"""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

SOURCE = "en"
DEFAULT = "en"
COOKIE = "ama_locale_v2"
COOKIE_MAX_AGE = 365 * 24 * 3600
LOCALE_DIR = Path(__file__).parent / "locales"

_locale: ContextVar[str] = ContextVar("console_locale", default=SOURCE)
# GET·HEAD 요청일 때만 (경로, 쿼리)를 둔다. POST 결과 화면에서는 None이고, 그 화면의 GET 주소(page_url)로 언어를 바꾼다.
_request_path: ContextVar[tuple[str, tuple[tuple[str, str], ...]] | None] = ContextVar("console_path", default=("/", ()))
_page_url: ContextVar[str | None] = ContextVar("console_page_url", default=None)
_SAFE_METHODS = frozenset({"GET", "HEAD"})


def language_names(directory: Path = LOCALE_DIR) -> dict[str, str]:
    """언어 코드 → 그 언어로 쓴 이름(English, 한국어). locales/languages.json 한 곳에 둔다."""
    return json.loads((directory / "languages.json").read_text(encoding="utf-8"))


def discover_locales(directory: Path = LOCALE_DIR) -> tuple[str, ...]:
    """지원 언어 = 원문(영어) + locales/ 아래 카탈로그 폴더. 폴더와 languages.json 이름이 어긋나면 시작하지 않는다."""
    folders = sorted(path.name for path in directory.iterdir() if path.is_dir())
    if SOURCE in folders:
        raise ValueError(f"원문 언어({SOURCE})는 카탈로그 폴더를 두지 않습니다")
    locales = (SOURCE, *folders)
    names = language_names(directory)
    if set(names) != set(locales):
        raise ValueError(f"languages.json {sorted(names)}와 카탈로그 폴더 {sorted(locales)}가 다릅니다")
    return locales


LOCALES = discover_locales()
LANGUAGE_NAMES: dict[str, str] = language_names()


def load_catalog(lang: str, directory: Path = LOCALE_DIR) -> dict[str, str]:
    merged: dict[str, str] = {}
    for path in sorted((directory / lang).glob("*.json")):
        for source, text in json.loads(path.read_text(encoding="utf-8")).items():
            if source in merged and merged[source] != text:
                raise ValueError(f"{path.name}: {source!r} 번역이 다른 파일과 다릅니다")
            merged[source] = text
    return merged


# 원문 언어(영어)는 카탈로그가 없다. 키는 영어 원문, 값은 그 언어 번역이다.
CATALOGS: dict[str, dict[str, str]] = {lang: load_catalog(lang) for lang in LOCALES if lang != SOURCE}


def current() -> str:
    return _locale.get()


def languages() -> list[tuple[str, str]]:
    """언어 전환에 그릴 (코드, 이름). LOCALES 순서다."""
    return [(lang, LANGUAGE_NAMES[lang]) for lang in LOCALES]


@contextmanager
def use(lang: str) -> Iterator[None]:
    token = _locale.set(lang)
    try:
        yield
    finally:
        _locale.reset(token)


def gettext(message: str, **params: Any) -> str:
    lang = current()
    text = CATALOGS.get(lang, {}).get(message, message)
    return text % params if params else text


_ = gettext


def pgettext(context: str, message: str, **params: Any) -> str:
    """같은 영어가 문맥마다 다른 번역이 될 때(예: 일정 변경 표의 'Change'=변경, 지표 표의 'Change'=변화). 키는 'context|원문'."""
    lang = current()
    text = CATALOGS.get(lang, {}).get(f"{context}|{message}", message)
    return text % params if params else text


def label(labels: dict[str, str], key: str | None, default: str | None = None) -> str:
    """상태 코드 → 표시명. 사전에 없으면 default(없으면 코드 자체, 빈 값은 '-')."""
    text = labels.get(key or "")
    if text is None:
        text = default if default is not None else (key or "-")
    return gettext(text)


def negotiate(query: str | None, cookie: str | None, accept_language: str) -> str:
    for candidate in (query, cookie):
        if candidate in LOCALES:
            return candidate
    return DEFAULT


@contextmanager
def request_path(method: str, path: str, query: tuple[tuple[str, str], ...]) -> Iterator[None]:
    token = _request_path.set((path, query) if method.upper() in _SAFE_METHODS else None)
    try:
        yield
    finally:
        _request_path.reset(token)


@contextmanager
def page_url(url: str | None) -> Iterator[None]:
    """POST 결과 화면이 그리는 화면의 GET 주소. POST 전용 경로로 언어를 바꾸면 405가 나므로 이 주소를 쓴다."""
    token = _page_url.set(url)
    try:
        yield
    finally:
        _page_url.reset(token)


def lang_url(lang: str) -> str:
    """지금 화면을 다른 언어로 여는 URL. 큐 반영 확인용 since/n은 뺀다. POST 결과 화면은 그 화면의 GET 주소(없으면 홈)로 간다."""
    current_path = _request_path.get()
    if current_path is None:
        split = urlsplit(_page_url.get() or "/")
        current_path = (split.path or "/", tuple(parse_qsl(split.query, keep_blank_values=True)))
    path, query = current_path
    kept = [(k, v) for k, v in query if k not in {"lang", "since", "n"}]
    return f"{path}?{urlencode([*kept, ('lang', lang)])}"


class LocaleMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        query = request.query_params.get("lang")
        lang = negotiate(query, request.cookies.get(COOKIE), request.headers.get("accept-language", ""))

        async def send_with_cookie(message: Message) -> None:
            if message["type"] == "http.response.start" and query in LOCALES:
                MutableHeaders(scope=message).append(
                    "set-cookie", f"{COOKIE}={lang}; Path=/; Max-Age={COOKIE_MAX_AGE}; SameSite=Lax")
            await send(message)

        locale_token = _locale.set(lang)
        try:
            with request_path(request.method, request.url.path, tuple(request.query_params.multi_items())):
                await self.app(scope, receive, send_with_cookie)
        finally:
            _locale.reset(locale_token)
