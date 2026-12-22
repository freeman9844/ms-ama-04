"""uvicorn 진입점: uvicorn console.main:app"""

import logging
import sys

from shared import otel

# FastAPI 자동 계측은 send/receive 스팬을 끌 수 없어 끄고, 앱을 만든 뒤 직접 계측한다(policy.main과 같다).
OTEL_ON = otel.configure_monitor("console", fastapi_auto=False)

from console.adapters import build_deps  # noqa: E402 - OTel 설정 뒤에 FastAPI를 만든다
from console.app import create_app  # noqa: E402

# 채팅 메타데이터(신청 ID·결과·지연·토큰)만 stdout으로 남긴다. 다른 로거 수준은 바꾸지 않는다.
_chat_log = logging.getLogger("console.chat")
_chat_log.setLevel(logging.INFO)
_chat_log.addHandler(logging.StreamHandler(sys.stdout))
# 영문 화면 기계 번역 결과 메타데이터(console.translate)도 같은 방식으로 남긴다. /system 번역 품질 신호의 원천이다.
_translate_log = logging.getLogger("console.translate")
_translate_log.setLevel(logging.INFO)
_translate_log.addHandler(logging.StreamHandler(sys.stdout))
# 규정 해설 검색의 manual_retrieval 이벤트는 `console` 로거의 OTel 핸들러로 App Insights에 간다. INFO만 열면 된다.
logging.getLogger("console.manual").setLevel(logging.INFO)

app = create_app(build_deps())

if OTEL_ON:
    otel.instrument_fastapi(app)