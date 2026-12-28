"""1219 장표에서 잰 스타일 토큰. 좌표는 1280×720 px 프레임 기준이다."""

FONT = "Malgun Gothic"
EMU_PER_PX = 9525
SLIDE_W, SLIDE_H = 1280, 720

C = {
    "dark": "0B3C49", "teal": "0E7C86",
    "ink": "1E2A30", "gray": "5B6770", "line": "C9D6D9",
    "pale": "F4F8F8", "mint": "E6F4F1",
    "cream": "FDF3DC", "amber": "D98E04", "brown": "8A5A00",
    "card": "124F5E", "gold": "FFD58A",
    "d_label": "7FD1C7", "d_body": "CFE6EA", "d_card": "B7D5DA", "d_page": "A9C4CA",
    "white": "FFFFFF",
}

LEFT, WIDTH = 48, 1184
BODY_TOP, BODY_BOTTOM, GAP = 150, 600, 12
BODY_TOP_NO_LEAD = 114
BAND_BOTTOM = 672
COL_LEFT_W, COL_GAP, COL_RIGHT_W = 470, 20, 694
ROW_GAP = 16

MIN_PT, STEP_PT, LINE, PAD = 12.0, 0.5, 1.25, 8
BODY_PT = 12.0

ACT_VALUE_LABEL = {1: "비즈니스 가치", 2: "기술 가치", 3: "기술 가치", 4: "기술 가치", 5: "비즈니스 가치"}
APPENDIX_VALUE_LABEL = "요점"

# deck.lang별 틀 문구. ko가 기본이다.
LABELS = {
    "ko": {"appendix": "A{n} · 부록 · {section}", "act_value": ACT_VALUE_LABEL, "value": "기술 가치",
           "appendix_value": APPENDIX_VALUE_LABEL, "criterion": "평가 기준", "evidence": "근거 장"},
    "en": {"appendix": "A{n} · Appendix · {section}",
           "act_value": {1: "Business value", 2: "Technical value", 3: "Technical value", 4: "Technical value",
                         5: "Business value"},
           "value": "Technical value", "appendix_value": "Key point", "criterion": "Criterion", "evidence": "Evidence"},
}
