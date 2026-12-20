"""런타임 진입점 공통 로깅 설정. 앱 로거는 INFO, SDK·전송 계층 로거는 WARNING으로 둔다.

SDK 로거가 INFO로 올라가면 요청·응답 헤더가 전부 Log Analytics로 들어가 일일 한도를 잡아먹는다.
"""

import logging

FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"
NOISY_LOGGERS = (
    "azure",
    "azure.core.pipeline.policies.http_logging_policy",
    "azure.servicebus",
    "azure.servicebus._pyamqp",
    "azure.identity",
    "urllib3",
    "httpx",
    "httpcore",
)


def configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format=FORMAT)
    # 루트에 핸들러가 이미 있으면 basicConfig가 레벨을 바꾸지 않으므로 직접 지정한다.
    logging.getLogger().setLevel(logging.INFO)
    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
