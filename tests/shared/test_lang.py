import pytest

from shared.lang import detect_lang, needs_translation


@pytest.mark.parametrize(
    ("text", "lang"),
    [
        ("Verify the $700.01 deposit", "en"),
        ("정산 확인", "ko"),
        ("R104 · 12.5%", None),
        ("[[BIZNAME_0a1b2c3d4e]] 2026-11-03", None),  # 토큰 안의 영문은 단어로 세지 않는다
        ("[[BIZNAME_0a1b2c3d4e]] 매출 감소", "ko"),
        ("DSCR 1.2x 확인", "ko"),
        ("", None),
        (None, None),
        (12, None),
    ],
)
def test_detect_lang(text, lang):
    assert detect_lang(text) == lang


def test_needs_translation_skips_target_and_unknown():
    assert needs_translation("정산 확인", "en") and needs_translation("Verify the deposit", "ko")
    assert not needs_translation("정산 확인", "ko") and not needs_translation("Verify the deposit", "en")
    assert not needs_translation("R104 · 12.5%", "ko")
