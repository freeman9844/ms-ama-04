# AI 워커 자동 확장 기고문 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 아키텍트와 기술 임원이 워커 증설과 모델 호출량 제어를 구별할 수 있는 영문 기고문 한 편을 완성한다.

**Architecture:** 상한이 작동하지 않은 재측정으로 시작한다. 요청 경로, 두 회차의 근거, 가상의 용량 계산, 검증 방법으로 이어간다.

**Tech Stack:** Markdown, Azure Service Bus, Container Apps(KEDA), API Management(APIM), Microsoft Foundry.

**Spec:** [기고문 설계](../specs/2026-12-23-token-aware-autoscaling-article-design.md)

## Global Constraints

- 설계의 영문 제목과 1,500~2,000단어 분량을 지킨다. 기존 블로그·백서 변경, 외부 게시와 배포는 제외한다.
- 고객 데이터가 아닌 합성 신청을 사용한 측정이다. 추정 비용을 청구액으로 쓰지 않는다.

## Review Focus

- 상한 4와 실제 최대 3을 구분한다.
- 429 응답 건수와 심사 단계 실패, 최종 도달을 구분한다.
- APIM의 제품별 제한을 모델 자체의 용량으로 해석하지 않는다.
- 여러 모델 호출이 발생하는 신청 한 건과 개별 호출을 구분한다.
- 예시와 제안을 실측·구현 결과로 오해하지 않게 한다.

---

### Task 1: 독립 기고문 작성

**Files:** `docs/token-aware-autoscaling.en.md` 신규 작성.

**Interfaces:** [첫 시험](../../../ops/reports/load-20261219003724/scale-pause.md), [재측정](../../../ops/reports/load-20261219022222/scale.md), `infra/modules/apim.bicep`, `infra/resources.bicep`, `src/runtime/worker.py`를 근거로 읽는다. 결과물은 외부 블로그용 Markdown 한 편이다.

- [ ] **1.** 447→7 도입부, 병목이 커지는 과정, 비교표, 개선을 단정할 수 없는 이유를 쓴다.
- [ ] **2.** 분당 토큰 예산과 작업당 토큰으로 가상의 처리량을 계산하고 상한이 실제 개입하는 부하 시험 및 설계 질문을 제안한다.
- [ ] **3.** 원본과 대조해 두 회차 최대 복제본 7·3, 429 응답 447·7, 분석 호출 실패 2·0, 심사역 도달 각 48/48을 확인한다. 제품별 250,000 TPM, 작업당 여러 호출, 가정과 실측의 표기를 검토한다.
- [ ] **4.** `(Get-Content -Raw docs\token-aware-autoscaling.en.md | Measure-Object -Word).Words`로 분량을 확인한다. `git add -- docs\token-aware-autoscaling.en.md` 후 `git diff --cached --check` 출력이 없어야 한다.
- [ ] **5.** 계획과 원고만 `docs: AI 워커 자동 확장 영문 기고문 작성`으로 로컬 커밋한다.
