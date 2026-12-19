# Service Bus 워커 런타임(역할별 Container Apps와 job-wake). 빌드 컨텍스트는 저장소 루트입니다:
#   az acr build -f src/runtime/Dockerfile .
# 역할은 Container Apps args로 넘깁니다(journey, agent-assemble, agent-assess, consent, monitoring, wake).
# 운영 작업 outbox-pending·cutover [--dry-run]도 같은 이미지(job-wake 1회 실행)로 돕니다(runtime/cutover.py 포함).
FROM mcr.microsoft.com/azurelinux/base/python:3.12@sha256:1c2474330800aa8e2d29a823d4efbf55100360284a5823dd5fd74a14c10d6c37
# 고정 digest 이후 공개된 OS 패키지 CVE(Trivy CRITICAL/HIGH)를 빌드 시점 azl3 저장소 수정본으로 올린다.
RUN tdnf -y upgrade && tdnf clean all
RUN python3 -m venv /opt/venv
COPY requirements-runtime.txt /tmp/requirements.txt
RUN /opt/venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt
COPY src/shared /app/shared
COPY src/agents /app/agents
COPY src/policy /app/policy
COPY src/orchestrator/journey /app/orchestrator/journey
COPY src/runtime /app/runtime
ENV PYTHONPATH=/app:/app/orchestrator PYTHONUNBUFFERED=1
WORKDIR /app
USER 65532
CMD ["/opt/venv/bin/python", "-m", "runtime"]
