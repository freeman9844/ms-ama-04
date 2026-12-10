# 묶음 C: 공급망·코드 정리·인프라 관측 보강 설계

## 의도

전체 리뷰에서 남은 보안·운영 성숙도 지적을 닫는다. 심사관이 저장소와 실제 환경을 보았을 때 "공급망 관리가 없다", "평가와 운영이 다르게 돈다", "로그가 빠진 리소스가 있다"는 지적이 나오지 않게 한다. 데모 기능과 화면은 바꾸지 않는다.

## 접근(사용자 선택)

1. **C1·C3 + C2(추가 변경만, 로컬 what-if 뒤 배포)** — 선택. 저장소 개선을 먼저 하고, 라이브 환경은 리소스를 지우거나 바꾸지 않는 추가 변경만 한다.
2. C1·C3만 — 라이브 인프라를 건드리지 않지만 진단 설정·LAW 상한 지적이 남는다.
3. 전부(`gpt-5.4-mini` 삭제 포함) — 되돌릴 수 없는 삭제가 들어가 데모 직전 위험이 크다.

순서는 C1 → C3 → C2, 각각 별도 PR이다. 머지 전에는 매번 묻는다.

## C1. CI·공급망(PR 1)

- `.github/dependabot.yml`: `pip`(`/`, `/src/orchestrator`), `docker`(Dockerfile이 있는 각 디렉터리), `github-actions`(`/`). 주 1회, 생태계별 그룹 PR.
- 모든 워크플로 액션을 커밋 SHA로 고정하고 줄 끝 주석에 태그를 남긴다(`# v4`).
- 베이스 이미지 5개(`mcr.microsoft.com/azurelinux/base/python:3.12`)를 digest로 고정한다. 갱신은 Dependabot이 한다.
- `tests.yml`에 이미지 잡을 더한다. 5개 Dockerfile을 저장소 루트 컨텍스트로 `docker build`(push 없음)하고 Trivy로 스캔한다. 수정판이 있는 CRITICAL·HIGH만 실패시킨다(`ignore-unfixed`). 첫 실행에서 걸리면 패키지·베이스 갱신으로 해결하고, 못 고치는 것만 `.trivyignore`에 사유와 함께 둔다.

## C3. 코드 정리(PR 2)

- 평가 `MeteredTransport`(`src/evals/metering.py`)가 운영 `FoundryAgents._call`(`src/agents/runtime.py`)처럼 연결 단계 오류(`httpx.ConnectError`·`httpx.ConnectTimeout`)를 재시도한다. 재시도 수는 계량에 남긴다.
- `time.sleep`에 기대는 테스트 3곳(`tests/console/conftest.py:42`, `tests/console/test_system_service.py:138`, `:386`)을 조건 대기로 바꾼다. 실제 지연을 흉내 내는 `conftest.py`는 대기 대신 이벤트로 바꿀 수 있는지 계획에서 본다.
- `prices.json` 로더를 하나로 합친다(`src/opsmetrics/prices.py`의 `load_prices`와 `src/evals/__main__.py`의 `load_prices`). 이미지 안에서도 같은 파일을 읽어야 한다.
- 제품 한도: `src/shared/money.py`의 `MIN_REQUEST_CENTS`·`MAX_REQUEST_CENTS`와 정책 YAML(`src/policy/rulesets/usd-v1.yaml`·`usd-v2.yaml`)의 `min_amount_cents`·`max_amount_cents`가 같다는 테스트를 둔다. 정의를 한곳으로 옮기지는 않는다(정책 YAML은 버전별 기록이라).
- 파일럿 CSV 열과 출력 키의 `krw`를 `usd`로 바꾼다(`src/opsmetrics` 파일럿 모듈, `tests/opsmetrics/test_pilot.py`·`test_officer_pilot.py`, `docs/business-case.md:132,180`). 이력 서술은 그대로 둔다.

## C2. 인프라 관측(PR 3, 라이브 배포)

- 진단 설정을 Log Analytics(`log-amalend`)로 더한다: Service Bus 네임스페이스(`allLogs`, `AllMetrics`), Foundry 계정(`audit`, `AllMetrics`).
- Log Analytics 일일 상한 2 GB. 근거: 최근 31일 과금 수집량 평균 0.36 GB/일, 최대 0.92 GB/일(부하 시험일).
- 배포: 로컬 what-if로 추가만 있는지 확인 → 배포 → `ops smoke`. what-if에 수정·삭제가 보이면 배포하지 않고 묻는다. 결과는 `docs/runbook/deploy-history.md`에 남긴다.

## 비목표(내 판단)

- `settlement_profile`(늘 `None`) 제거: 저장 문서와 재생 결과 계약에 걸려 있어 이득보다 위험이 크다.
- `pytest-xdist` 도입: 전체 6.5분이고, 공유 상태가 있는 테스트가 병렬에서 흔들릴 위험이 이득보다 크다.
- CI what-if: GitHub에 Azure 자격 증명을 줘야 해서 노출이 늘어난다.
- Function App 진단 설정: 로그는 이미 Application Insights로 간다.
- `gpt-5.4-mini` 배포 삭제: 되돌릴 수 없어 C2 배포 때 따로 묻는다.

## 빌더에게 남긴 것

- Dependabot 그룹 이름·라벨, Trivy 액션 버전, 조건 대기 방식, 로더를 합친 뒤의 함수 위치.
- C2의 Bicep 모듈 배치(기존 `diagnosticSettings` 모듈 패턴을 따른다).
