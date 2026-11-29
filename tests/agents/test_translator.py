import dataclasses
import json

import pytest

from agents.gateway import GatewayRunner
from agents.runtime import AgentError, AgentRun
from agents.translator import (
    GLOSSARY_DIR, INSTRUCTIONS, TRANSLATOR_AGENT, Translations, Translator, glossary, translator_spec,
)
from console import i18n
from tests.agents.test_officer_chat import FakeRunner


def _run(translations, cid="conv-1"):
    return AgentRun(TRANSLATOR_AGENT, "1", cid, Translations(translations=translations), [], 30, 1,
                    input_tokens=40, output_tokens=12)


def test_translate_sends_texts_in_order_and_deletes_conversation():
    runner = FakeRunner(result=_run(["  Food  ", "Sharp revenue drop"]))
    result = Translator(runner, "gpt-6-luna").translate(["식품", "매출 급감"], "ko", "en")
    assert result.translations == ["Food", "Sharp revenue drop"]
    assert (result.input_tokens, result.output_tokens) == (40, 12)
    spec, payload, handlers, _ = runner.calls[0]
    assert spec.name == TRANSLATOR_AGENT and spec.tools == () and handlers == {}
    assert payload == {"source": "ko", "target": "en", "glossary": glossary("ko", "en"), "texts": ["식품", "매출 급감"]}
    assert payload["glossary"]["정산"] == "settlement"
    assert runner.deleted == ["conv-1"]


def test_translate_carries_language_pair_and_glossary_in_payload_only():
    runner = FakeRunner(result=_run(["정산 보류", "x"]))
    Translator(runner, "gpt-6-luna").translate(["Settlement hold", "x"], "en", "ko")
    spec, payload, _, _ = runner.calls[0]
    assert (payload["source"], payload["target"]) == ("en", "ko")
    assert payload["glossary"]["settlement"] == "정산"
    # 지시문은 언어 중립이라 언어 쌍이 달라도 에이전트 정의(버전)는 하나다.
    assert spec == translator_spec("gpt-6-luna")


def test_unknown_language_pair_has_empty_glossary():
    runner = FakeRunner(result=_run(["x"]))
    Translator(runner, "gpt-6-luna").translate(["Sales fell"], "en", "ja")
    assert runner.calls[0][1]["glossary"] == {}


def test_instructions_name_real_token_format():
    assert "[[BIZNAME_" in INSTRUCTIONS and "[ORG_" not in INSTRUCTIONS


def test_instructions_are_language_neutral_without_won_conversion():
    assert "₩" not in INSTRUCTIONS and "만 원" not in INSTRUCTIONS and "원 단위" not in INSTRUCTIONS
    assert "한국어 → 영어" not in INSTRUCTIONS
    assert all(word in INSTRUCTIONS for word in ("source", "target", "glossary", "$"))


@pytest.mark.parametrize("pair", [("en", "ko"), ("ko", "en")])
def test_glossary_files_have_nonempty_terms(pair):
    terms = json.loads((GLOSSARY_DIR / f"{pair[0]}-{pair[1]}.json").read_text(encoding="utf-8"))
    assert 20 <= len(terms) <= 60
    assert all(isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip() for k, v in terms.items())


def test_glossary_matches_console_catalog_and_reverse_pair():
    en_ko, ko_en = glossary("en", "ko"), glossary("ko", "en")
    catalog = {k.lower(): v for k, v in i18n.CATALOGS["ko"].items()}
    # 콘솔 화면 문구와 데이터 번역이 같은 말을 쓴다.
    assert {t: v for t, v in en_ko.items() if t in catalog and catalog[t] != v} == {}
    assert {ko: en for ko, en in ko_en.items() if en_ko.get(en) != ko} == {}


def test_translate_rejects_count_mismatch():
    runner = FakeRunner(result=_run(["only one"]))
    with pytest.raises(AgentError):
        Translator(runner, "gpt-6-luna").translate(["하나", "둘"], "ko", "en")
    assert runner.deleted == ["conv-1"]


def test_gateway_routes_translator_connection():
    seen = []

    class Inner:
        def run(self, spec, input_text, handlers, **kwargs):
            seen.append(spec.model)
            return dataclasses.replace(_run(["x"]), model=spec.model)

    GatewayRunner(Inner()).run(translator_spec("gpt-6-luna"), "{}", {})
    assert seen == ["gw-translator/gpt-6-luna"]
