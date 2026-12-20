# Mock MyData, tax and PG API. Replicas share the private grant authority.
# 빌드 컨텍스트는 저장소 루트입니다: az acr build -f src/mockapis/Dockerfile .
FROM mcr.microsoft.com/azurelinux/base/python:3.12@sha256:1c2474330800aa8e2d29a823d4efbf55100360284a5823dd5fd74a14c10d6c37
# 고정 digest 이후 공개된 OS 패키지 CVE(Trivy CRITICAL/HIGH)를 빌드 시점 azl3 저장소 수정본으로 올린다.
RUN tdnf -y upgrade && tdnf clean all
RUN python3 -m venv /opt/venv
COPY requirements-api.txt /tmp/requirements.txt
RUN /opt/venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt
COPY src/shared /app/shared
COPY src/mockapis /app/mockapis
ENV PYTHONPATH=/app PYTHONUNBUFFERED=1
WORKDIR /app
USER 65532
EXPOSE 8000
CMD ["/opt/venv/bin/uvicorn", "mockapis.main:app", "--host", "0.0.0.0", "--port", "8000"]
