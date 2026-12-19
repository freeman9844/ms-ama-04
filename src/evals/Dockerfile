# 평가 하니스 Job. 빌드 컨텍스트는 저장소 루트입니다: az acr build -f src/evals/Dockerfile .
# policy·mockapis는 엔진·합성기만 쓰므로 FastAPI 런타임은 필요 없습니다.
FROM mcr.microsoft.com/azurelinux/base/python:3.12@sha256:1c2474330800aa8e2d29a823d4efbf55100360284a5823dd5fd74a14c10d6c37
# 고정 digest 이후 공개된 OS 패키지 CVE(Trivy CRITICAL/HIGH)를 빌드 시점 azl3 저장소 수정본으로 올린다.
RUN tdnf -y upgrade && tdnf clean all
RUN python3 -m venv /opt/venv
COPY requirements-eval.txt /tmp/requirements.txt
RUN /opt/venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt
COPY src/shared /app/shared
COPY src/agents /app/agents
COPY src/policy /app/policy
COPY src/mockapis /app/mockapis
COPY src/evals /app/evals
COPY src/opsmetrics /app/opsmetrics
COPY src/opsjob /app/opsjob
# opsjob이 신청을 journey 큐에 보낼 때 쓰는 송신 모듈만 복사한다(R3).
COPY src/runtime/__init__.py src/runtime/bus.py /app/runtime/
ENV PYTHONPATH=/app PYTHONUNBUFFERED=1
WORKDIR /app
# 리포트 기본 경로(eval/reports/<실행 이름>). /app은 root 소유라 비루트 사용자에게 미리 넘긴다
RUN mkdir -p /app/eval/reports && chown -R 65532:65532 /app/eval
USER 65532
CMD ["/opt/venv/bin/python", "-m", "evals"]
