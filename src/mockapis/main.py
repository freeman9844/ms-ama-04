"""uvicorn 진입점: `uvicorn mockapis.main:app`"""

import os

from shared import otel

# FastAPI 자동 계측은 send/receive 스팬을 끌 수 없어 끄고, 앱을 만든 뒤 직접 계측한다(policy.main과 같다).
OTEL_ON = otel.configure_monitor("mockapis", fastapi_auto=False)

from azure.identity import ManagedIdentityCredential  # noqa: E402 - OTel 설정 뒤에 FastAPI를 만든다
from azure.storage.blob import ContainerClient  # noqa: E402
from mockapis.app import demo_app  # noqa: E402
from mockapis.consent import BlobConsentRegistry  # noqa: E402

app = demo_app(
    registry=BlobConsentRegistry(ContainerClient.from_container_url(
        os.environ["MOCK_AUTHORITY_URL"], credential=ManagedIdentityCredential(client_id=os.environ["AZURE_CLIENT_ID"])
    )),
)

if OTEL_ON:
    otel.instrument_fastapi(app)