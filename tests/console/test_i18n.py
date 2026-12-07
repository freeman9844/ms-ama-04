import ast
import importlib
import json
import pkgutil
import re
from html import escape, unescape
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import console
from console import i18n
from console.app import create_app
from consolepreview import fixtures
from shared.sellers import USD_CHANNEL_NAMES

ROOT = Path(__file__).resolve().parents[2]
CONSOLE = ROOT / "src" / "console"
TEMPLATES = sorted((CONSOLE / "templates").glob("*.html"))
HANGUL = re.compile(r"[가-힣]")
JINJA = re.compile(r"\{\{.*?\}\}|\{%.*?%\}|\{#.*?#\}", re.S)
HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
# 따옴표 문자열 중 대문자로 시작하는 영어 단어가 든 것. CSS 클래스·키 같은 소문자 코드값은 뺀다.
ENGLISH_LITERAL = re.compile(r"""(["'])((?:(?!\1).)*?\b[A-Z][a-z]+\b(?:(?!\1).)*?)\1""", re.S)
ENGLISH_WORD = re.compile(r"[A-Za-z][A-Za-z']*")
TEMPLATE_MSGID = re.compile(r"""(?<![\w.])_\(\s*(["'])((?:(?!\1).)*)\1""", re.S)
TEMPLATE_PMSGID = re.compile(r"""pgettext\(\s*"(\w+)",\s*"([^"]*)"\s*""")
PLACEHOLDER = re.compile(r"%\(\w+\)s|%%")
# 언어 이름은 각 언어로 적는다.
UNTRANSLATED_TEMPLATES = {"_lang.html"}
# 번역하지 않는 브랜드·통화·기술 용어. ok/degraded/failed는 에이전트 단계 결과 코드다.
ALLOWED_WORDS = {"A", "AMA", "Lending", "USD", "KST", "SLA", "SLO", "sha", "M", "ok", "degraded", "failed"}
# 라벨 중 두 언어가 같은 약어·제품명.
UNTRANSLATED_TEXTS = {"DSCR", "Application Gateway", "Cosmos DB", "Mock API", "Foundry", "Blob Storage", "Key Vault",
                      "AI Search", "Service Bus"}
# 라벨 튜플 안의 단위 코드("pct"·"usd")처럼 소문자 한 단어인 값.
CODE = re.compile(r"[a-z_]+")
KO = i18n.CATALOGS["ko"]
# 데이터 번역(셀러 상호·채널명)은 화면 문구가 아니다.
KO_DATA = json.loads((CONSOLE / "locales" / "ko" / "data.json").read_text(encoding="utf-8"))


@pytest.fixture
def preview():
    deps = fixtures.build_deps()
    return TestClient(create_app(deps), follow_redirects=False), deps


def test_first_visit_and_explicit_locale(preview):
    client, _ = preview
    client.cookies.set("lang", "ko")
    client.headers["Accept-Language"] = "ko-KR"
    html = client.get("/").text
    assert '<html lang="en">' in html and "Post-loan monitoring" in html
    assert '<html lang="ko">' in client.get("/?lang=ko").text
    assert '<html lang="ko">' in client.get("/").text


def test_lang_query_switches_and_sets_cookie(preview):
    client, _ = preview
    r = client.get("/loans?lang=en")
    assert '<html lang="en">' in r.text and "Post-loan monitoring" in r.text
    assert f"{i18n.COOKIE}=en" in r.headers["set-cookie"]
    assert '<html lang="en">' in client.get("/").text
    assert '<html lang="ko">' in client.get("/?lang=ko").text


def test_accept_language_picks_english_without_cookie(preview):
    client, _ = preview
    assert '<html lang="en">' in client.get("/", headers={"Accept-Language": "en-US,en;q=0.9"}).text
    assert '<html lang="en">' in client.get("/", headers={"Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8"}).text


def test_switch_link_keeps_path_and_drops_watch_params(preview):
    client, _ = preview
    html = client.get("/loans/app-20261103-p03?since=abc&n=2&lang=en").text
    assert 'href="/loans/app-20261103-p03?lang=ko"' in html


def _ko_link(html: str) -> str:
    return unescape(re.search(r'<a href="([^"]+)" lang="ko"', html).group(1))


def test_switch_link_on_post_result_opens_get_page(preview):
    # POST 결과 화면(오류 재표시·접수 화면)의 언어 전환은 POST 전용 경로가 아니라 그 화면의 GET 주소로 간다(405 방지).
    client, deps = preview
    client.cookies.set(i18n.COOKIE, "en")
    page = client.get("/applications/app-20261103-p01").text
    token = re.search(r'name="csrf" value="([0-9a-f]{64})"', page).group(1)
    loan = deps.monitoring.loans["app-20261103-p03"]
    seller = loan["applicant_id"]
    cases = [
        ("/applications/app-20261103-p01/decision", {"state": "stale", "decision": "approve"},
         "/applications/app-20261103-p01?lang=ko"),
        ("/loans/app-20261103-p03/replay", {}, "/loans/app-20261103-p03?lang=ko"),
        (f"/borrower/{seller}/plan", {"loan_id": loan["id"], "offer_id": "nope"}, f"/borrower/{seller}/plans?lang=ko"),
    ]
    for path, form, expected in cases:
        client.get("/?lang=en")
        resp = client.post(path, data={"csrf": token, **form})
        assert resp.status_code in (202, 409), path
        href = _ko_link(resp.text)
        assert href == expected
        assert client.get(href).status_code == 200


def test_switch_link_without_get_page_falls_back_to_home():
    with i18n.request_path("POST", "/applications/x/decision", ()):
        assert i18n.lang_url("ko") == "/?lang=ko"
        with i18n.page_url("/apply?applicant_id=s-1&since=x"):
            assert i18n.lang_url("ko") == "/apply?applicant_id=s-1&lang=ko"
    with i18n.request_path("GET", "/loans", (("lang", "en"),)), i18n.page_url("/elsewhere"):
        assert i18n.lang_url("ko") == "/loans?lang=ko"


def test_button_context_differs_from_status(preview):
    client, _ = preview
    assert "> Approve</label>" in client.get("/applications/app-20261103-p01?lang=en").text
    assert "> 승인</label>" in client.get("/applications/app-20261103-p01?lang=ko").text
    with i18n.use("en"):
        assert i18n.gettext("Approved") == "Approved" and i18n.pgettext("button", "Approve") == "Approve"
    with i18n.use("ko"):
        assert i18n.gettext("Approved") == "승인" and i18n.pgettext("button", "Approve") == "승인"


def test_catalog_placeholders_match():
    bad = {k: v for k, v in KO.items() if sorted(PLACEHOLDER.findall(k)) != sorted(PLACEHOLDER.findall(v))}
    assert bad == {}


def test_catalog_values_are_korean():
    assert [k for k, v in KO.items() if HANGUL.search(k) or not HANGUL.search(v)] == []


def _locale_dir(root: Path, folders: tuple[str, ...], names: dict[str, str]) -> Path:
    for folder in folders:
        (root / folder).mkdir()
    (root / "languages.json").write_text(json.dumps(names, ensure_ascii=False), encoding="utf-8")
    return root


def test_locales_come_from_catalog_folders(tmp_path):
    root = _locale_dir(tmp_path, ("ko", "ja"), {"en": "English", "ja": "日本語", "ko": "한국어"})
    assert i18n.discover_locales(root) == ("en", "ja", "ko")
    assert i18n.LOCALES == ("en", "ko") and i18n.LANGUAGE_NAMES == {"en": "English", "ko": "한국어"}


@pytest.mark.parametrize(("folders", "names"), [
    (("ko", "ja"), {"en": "English", "ko": "한국어"}),
    (("ko",), {"en": "English", "ja": "日本語", "ko": "한국어"}),
    (("en", "ko"), {"en": "English", "ko": "한국어"}),
], ids=["folder-without-name", "name-without-folder", "source-folder"])
def test_locale_folders_must_match_names(tmp_path, folders, names):
    with pytest.raises(ValueError):
        i18n.discover_locales(_locale_dir(tmp_path, folders, names))


def test_negotiate_falls_back_to_english():
    assert i18n.negotiate("xx", None, "") == "en"
    assert i18n.negotiate(None, "ko", "") == "ko"
    assert i18n.negotiate("xx", "ko", "ko-KR") == "ko"
    assert i18n.negotiate(None, "xx", "ko-KR") == "en"


LANG_SWITCH = re.compile(r'<span class="lang-switch">(.*?)</span>', re.S)
SWITCH_ITEM = re.compile(r'<strong>([^<]+)</strong>|<a href="[^"]*\blang=(\w+)" lang="\2" hreflang="\2">([^<]+)</a>')


@pytest.mark.parametrize("lang", i18n.LOCALES)
def test_lang_switch_follows_locales(preview, lang):
    client, _ = preview
    switch = LANG_SWITCH.search(client.get(f"/?lang={lang}").text).group(1)
    items = SWITCH_ITEM.findall(switch)
    names = [strong or name for strong, _, name in items]
    assert names == [i18n.LANGUAGE_NAMES[code] for code in i18n.LOCALES]
    assert [strong for strong, _, _ in items if strong] == [i18n.LANGUAGE_NAMES[lang]]
    assert [code for _, code, _ in items if code] == [code for code in i18n.LOCALES if code != lang]
    assert switch.count(" · ") == len(i18n.LOCALES) - 1


def test_old_locale_cookie_keeps_korean(preview):
    client, _ = preview
    assert '<html lang="ko">' in client.get("/", headers={"Cookie": f"{i18n.COOKIE}=ko"}).text


def test_conflicting_duplicates_are_rejected(tmp_path):
    (tmp_path / "ko").mkdir()
    (tmp_path / "ko" / "a.json").write_text('{"Applications": "신청"}', encoding="utf-8")
    (tmp_path / "ko" / "b.json").write_text('{"Applications": "신청 목록"}', encoding="utf-8")
    with pytest.raises(ValueError):
        i18n.load_catalog("ko", tmp_path)


def _template_msgids() -> set[str]:
    texts = [path.read_text(encoding="utf-8") for path in TEMPLATES]
    return ({m.group(2) for t in texts for m in TEMPLATE_MSGID.finditer(t)}
            | {f"{m.group(1)}|{m.group(2)}" for t in texts for m in TEMPLATE_PMSGID.finditer(t)})


def _python_msgids() -> set[str]:
    found = set()
    for path in CONSOLE.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
            texts = [a.value if isinstance(a, ast.Constant) and isinstance(a.value, str) else None for a in node.args[:2]]
            if name in {"_", "gettext"} and texts[0] is not None:
                found.add(texts[0])
            elif name == "pgettext" and len(texts) == 2 and None not in texts:
                found.add(f"{texts[0]}|{texts[1]}")
    return found


def test_every_msgid_has_korean():
    # 자리표시자만 있는 형식 문자열("%(platform)s %(score)s")은 옮길 말이 없다.
    msgids = {m for m in _template_msgids() | _python_msgids() if ENGLISH_WORD.search(PLACEHOLDER.sub("", m))}
    assert sorted(m for m in msgids if m not in KO) == []


def _label_values() -> set[str]:
    values = set()
    for info in pkgutil.iter_modules(console.__path__):
        if info.name == "main":  # 시작 시 환경 변수를 읽는다
            continue
        module = importlib.import_module(f"console.{info.name}")
        for name, obj in vars(module).items():
            if name.isupper() and name.endswith(("_LABELS", "_ERRORS")) and isinstance(obj, dict):
                for value in obj.values():
                    for text in value if isinstance(value, tuple) else (value,):
                        if isinstance(text, str) and not CODE.fullmatch(text):
                            values.add(text)
    return values


def test_every_label_has_korean():
    assert sorted(v for v in _label_values() if v not in KO and v not in UNTRANSLATED_TEXTS) == []


def test_every_alert_title_has_korean():
    alerts = json.loads((ROOT / "src" / "shared" / "ops_alerts.json").read_text(encoding="utf-8"))
    assert sorted(a["title"] for a in alerts if a["title"] not in KO) == []
    assert [a["name"] for a in alerts if HANGUL.search(a["title"])] == []


def _english_words(text: str) -> list[str]:
    return [w for w in ENGLISH_WORD.findall(text) if w not in ALLOWED_WORDS]


@pytest.mark.parametrize("path", [p for p in TEMPLATES if p.name not in UNTRANSLATED_TEMPLATES], ids=lambda p: p.name)
def test_template_text_goes_through_gettext(path):
    text = HTML_COMMENT.sub(" ", path.read_text(encoding="utf-8"))
    outside = re.sub(r"<script.*?</script>|<style.*?</style>", " ", JINJA.sub(" ", text), flags=re.S)
    # 태그와 속성(값·클래스)은 화면 글이 아니다.
    outside = re.sub(r"<[^>]*>|[\w-]+=\"[^\"]*\"", "\n", outside)
    loose = [line.strip() for line in outside.splitlines() if _english_words(line)]
    unwrapped = []
    for block in JINJA.finditer(text):
        if block.group(0).startswith("{#"):
            continue
        for lit in ENGLISH_LITERAL.finditer(block.group(0)):
            before = block.group(0)[:lit.start()].rstrip()
            wrapped = before.endswith("_(") or re.search(r'pgettext\(\s*"\w+",$', before)
            if not wrapped and _english_words(lit.group(2)):
                unwrapped.append(lit.group(0))
    assert loose == [] and unwrapped == []


def _data_strings(value, out: set[str], pattern: re.Pattern[str] = HANGUL) -> set[str]:
    if isinstance(value, str):
        if pattern.search(value):
            out.add(value)
    elif isinstance(value, dict):
        for v in value.values():
            _data_strings(v, out, pattern)
    elif isinstance(value, list | tuple):
        for v in value:
            _data_strings(v, out, pattern)
    return out


EN_PAGES = [
    "/", "/applications/new", "/applications/app-20261103-p01", "/applications/app-20261103-p06",
    "/loans", "/loans/app-20261103-p03", "/loans/app-20261103-p04", "/loans/app-20261103-p11",
    "/ops", "/grievances", "/borrower", "/apply?applicant_id=seller-dailylook-01",
    "/system", "/system/summary?hours=1", "/system/flow?hours=1", "/system/agents?hours=1", "/system/alerts?hours=1",
]
# 고객 콘솔 '내 대출 관리' 메뉴(신청 현황·상환 플랜·받은 안내·동의 관리·이의제기). 동의·이의 원문은 기계 번역 대기다.
CUSTOMER_PAGES = [f"/borrower/seller-dailylook-01{sub}" for sub in ("", "/plans", "/notices", "/consents", "/grievances")]


@pytest.mark.parametrize("page", EN_PAGES)
def test_english_page_has_no_korean_ui_text(preview, page):
    client, deps = preview
    data: set[str] = set()
    for source in (deps.store.docs, deps.monitoring.loans, deps.monitoring.alerts, deps.ops.data):
        _data_strings(source, data)
    data.update({"한국어", deps.demo_principal.name})
    html = client.get(page, headers={"Cookie": "ama_locale_v2=en"}).text
    html = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S)
    for text in sorted(data, key=len, reverse=True):
        html = html.replace(escape(text, quote=False), " ").replace(escape(text), " ").replace(text, " ")
    leftover = sorted({line.strip() for line in re.sub(r"<[^>]+>", "\n", html).splitlines() if HANGUL.search(line)})
    assert leftover == []


# 기계 번역 자리(data-mt·mt 클래스)는 데이터 원문이다.
MT_AREA = re.compile(r'<(\w+)\b[^>]*(?:\sdata-mt[\w-]*=|\sclass="(?:[^"]*\s)?mt[\s"])[^>]*>.*?</\1>', re.S)


@pytest.mark.parametrize("page", EN_PAGES + CUSTOMER_PAGES)
def test_korean_page_has_no_untranslated_ui_text(preview, page):
    client, deps = preview
    data: set[str] = set()
    for source in (deps.store.docs, deps.monitoring.loans, deps.monitoring.alerts, deps.ops.data):
        _data_strings(source, data, ENGLISH_WORD)
    data.update(USD_CHANNEL_NAMES.values())  # USD 셀러 채널명은 데이터다
    keys = {k.split("|", 1)[-1] for k in KO} - KO_DATA.keys() - data
    html = client.get(f"{page}{'&' if '?' in page else '?'}lang=ko").text
    assert page.startswith("/system/") or '<html lang="ko">' in html  # /system/* 부분 화면에는 <html>이 없다
    html = MT_AREA.sub(" ", re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S))
    texts = {unescape(t).strip() for t in re.split(r"<[^>]+>", html)}
    assert sorted(texts & keys) == []
