# 발표 스크립트 — AMALend — Agentic Cash-Flow Lending on Azure

1장 · L300 · 예상 1분 40초

## 1. (제목 없음)
_1분 40초 · 740자_

AMALend의 Azure 구축 완료(As-Built) 아키텍처입니다. Korea Central 단일 리전의 스포크 VNet(192.168.0.0/16, 6개 서브넷) 위에 모든 PaaS의 공용 접근을 끄고 11개 Private Endpoint와 8개 사용자 할당 관리 ID로 무키 인증을 적용했습니다.
상단 외부 진입은 Application Gateway WAF v2 하나로 단일화했고 운영자 IP 규칙이 fail-closed로 동작합니다. 중단 왼쪽의 내부 Container Apps 환경에는 심사역 콘솔(영문 기본 UI + 한국어 번역, Cosmos 읽기 전용), 결정적 YAML 정책 엔진(usd-v2, fail-closed), 동의 토큰 기반 Mock Data API, 운영·평가 잡 3종이 배치됩니다.
가운데 Journey Orchestrator(Durable Functions Flex Consumption)가 상태 그래프와 에이전트 도구 실행을 VNet 안에서 소유하고, 모든 LLM 호출은 내부 모드 APIM AI Gateway(Prompt Shields, 에이전트별 TPM 한도, 토큰 지표)와 Decision-1.1 API를 경유합니다.
오른쪽 Microsoft Foundry 영역은 이 아키텍처의 핵심으로, 실제 호출하는 9종 프롬프트 에이전트와 LLM 없는 결정적 USD 자료 수집(data-collection)을 여신 심사·사후 감시·콘솔 보조 3개 레인으로 구분했습니다. 심사 분석가(gpt-5.6-sol)와 독립 검토자(gpt-5.6-luna)는 최대 3라운드 비평 루프를 거치며, 추심 에이전트는 저위험 첫 연체만 자동 발송하고 고위험 건은 심사역 승인을 요구합니다. 2·3단계 상환일 이동 및 50:50 분할 자동 적용은 신청 시 선택 약관(aa-v1)에 사전 동의한 대출에만 실행됩니다.

> 출처: docs/architecture.md
docs/agents.md
docs/adr/ADR-013-tiered-post-loan-autonomy.md
infra/resources.bicep
