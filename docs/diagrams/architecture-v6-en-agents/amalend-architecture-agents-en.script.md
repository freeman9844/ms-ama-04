# 발표 스크립트 — AMALend — Agentic Cash-Flow Lending on Azure

1장 · L300 · 예상 3분 29초

## 1. (제목 없음)
_3분 29초 · 1619자_

AMALend의 Azure 구축 완료(As-Built) 아키텍처 v6입니다(2026-12-23 기준). Korea Central 단일 리전의 스포크 VNet(192.168.0.0/16) 위에 모든 PaaS의 공용 접근을 끄고 11개 Private Endpoint와 15개 사용자 할당 관리 ID로 무키 인증을 적용했습니다. 워커는 역할마다 ID를 따로 쓰고, Service Bus 권한은 그 역할이 쓰는 큐·토픽에만 줍니다.
상단 외부 진입은 Application Gateway WAF v2 하나로 단일화했고 운영자 IP 규칙이 fail-closed로 동작합니다. 중단 왼쪽의 내부 Container Apps 환경에는 심사역 콘솔(영문 기본 UI + 한국어 번역, Cosmos 읽기 전용), 결정적 YAML 정책 엔진(usd-v2, fail-closed), 동의 토큰 기반 Mock Data API, 잡 5종(smoke·eval·ops·rules 수동 실행·wake 1분 cron)이 배치됩니다.
v5의 Durable Functions 오케스트레이터는 Service Bus Premium + Container Apps 작업자 5종(wk-journey, wk-agent-assemble, wk-agent-assess, wk-consent, wk-monitoring)으로 바뀌었습니다(ADR-014). 작업자는 같은 ACA 환경(snet-apps-int)에서 KEDA로 큐 길이에 맞춰 0→N으로 늘어나고, 상태 그래프와 에이전트 도구 실행은 코드가 VNet 안에서 소유합니다. journey·consent 큐는 세션 큐로 신청·동의 단위 순서를 지키고, 중복 감지 1시간과 DLQ 알림을 둡니다. 임베딩을 제외한 모든 LLM 호출은 내부 모드 APIM AI Gateway(Prompt Shields, 에이전트별 TPM 한도, 토큰 지표)와 Decision-1.1 API를 경유합니다.
오른쪽 Microsoft Foundry 영역은 이 아키텍처의 핵심으로, 실제 호출하는 9종 프롬프트 에이전트와 LLM 없는 결정적 USD 자료 수집(data-collection)을 여신 심사·사후 감시·콘솔 보조 3개 레인으로 구분했습니다. 심사 분석가(gpt-5.6-sol)와 독립 검토자(gpt-5.6-luna)는 최대 3라운드 비평 루프를 거치며, 추심 에이전트는 저위험 첫 연체만 자동 발송하고 고위험 건은 심사역 승인을 요구합니다. 2·3단계 상환일 이동 및 50:50 분할 자동 적용은 신청 시 선택 약관(aa-v1)에 사전 동의한 대출에만 실행됩니다.
스토리지 stfn에는 이제 consent-authority blob만 남았고 Queue·Table Private Endpoint와 Cosmos leases 컨테이너는 제거했습니다. 빈 snet-functions 서브넷은 2026-12-20에 Bicep에서 제거했습니다.
하단 청록색 규칙 저장소는 2026-12-22에 추가했습니다. Blob 계정 strul의 rulesets 컨테이너(WORM 1,825일)에 규칙 세트 YAML과 규정 해설 Markdown을 두고, App Configuration(appcs)에는 버전 포인터만 둡니다. 둘 다 Private Endpoint 전용이고 로컬 인증을 껐습니다. 쓰기는 job-rules(id-rules)만 하고, 정책 엔진·콘솔·eval은 읽기만 합니다. RULES_STORE_ENABLED 기본값은 false라서 그때는 번들 YAML을 씁니다.
하늘색 경로는 같은 날 추가한 규정 해설 검색입니다. AI Search는 이제 에이전트 벡터 저장소와 함께 하이브리드(BM25+벡터) 인덱스 policy-manual도 서빙합니다. 콘솔은 Search Index Data Reader로 검색하고, job-rules가 인덱스를 씁니다. 임베딩(text-embedding-3-small)은 둘 다 관리 ID로 Foundry를 직접 호출하며, APIM을 거치지 않는 ADR-010의 예외입니다.

> 출처: docs/architecture.md
docs/agents.md
docs/adr/ADR-013-agent-autonomy-mapping.md
docs/adr/ADR-014-servicebus-aca-runtime.md
infra/resources.bicep
