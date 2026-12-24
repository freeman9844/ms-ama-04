# AI Gateway 호출 경로 추적 기고문 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 독자가 에이전트와 모델 사이의 API 호환성 문제를 재현하고 모델 교체 판단과 구분할 수 있는 한영 기고문을 쓴다.

**Architecture:** 앱과 Foundry 사이의 요청을 기준점으로 고정한다. Foundry 연결부터 APIM 작업까지 추적한 후 같은 업무에서의 평가 결과로 마무리한다.

**Tech Stack:** Markdown, Microsoft Foundry, Azure API Management, Bicep.

**Spec:** [API 호출 경로 추적 설계](../specs/2026-12-24-ai-gateway-api-trace-article-design.md)

## Global Constraints

- 영문 1,500~2,000단어 내외, 한글 검토본과 동일한 경로도·비교표·근거를 사용한다.
- 기존 원고 및 서비스 설정 변경, 외부 게시, 고객 정보와 연결 자격 증명 노출은 제외한다.

## Review Focus

- 앱의 Responses 요청과 Foundry의 모델 요청은 별개임을 설명한다.
- 두 연결의 URL과 `model` 위치가 Bicep과 일치해야 한다.
- 호환되지 않은 후보 6개를 모두 같은 HTTP 오류로 쓰지 않는다.
- 단건 응답 200과 업무 평가 성공을 구별한다.
- 평가서 수와 검토 통과율의 분모를 구별하고 다른 모델의 차이를 API 효과로 돌리지 않는다.

---

### Task 1: 영문 원고 및 한글 검토본

**Files:** `docs/ai-gateway-api-trace.en.md`, `docs/ai-gateway-api-trace.md` 신규 작성.

**Interfaces:** 설계에서 연결한 코드·Bicep·보고서와 `eval/reports/job-eval-mwr34cq/report.md`를 읽고 독립 Markdown 문서 두 편을 만든다.

- [ ] **1.** 두 호출 구간을 보여 주는 텍스트 경로도, 연결 설정 발췌, 최초 평가와 탐침 및 재평가 결과를 영문으로 쓴다.
- [ ] **2.** 같은 흐름으로 한글본을 쓰고 두 언어에서 모델 이름·기술 용어·수치·출처를 대조한다.
- [ ] **3.** 연결과 요청 필드는 `gateway-connections.bicep` 및 `apim.bicep`에, 후보 수와 판정은 설계에 연결한 비교 보고서 두 편에 대조한다. 재평가에서 두 후보의 평가서가 각각 7/17과 16/17이고 운영 모델은 유지했음을 확인한다.
- [ ] **4.** `(Get-Content -Raw docs\ai-gateway-api-trace.en.md | Measure-Object -Word).Words`로 영문 분량을 확인한다. 신규 세 파일만 스테이징하고 `git diff --cached --check`에서 오류가 없어야 한다.
- [ ] **5.** 계획과 두 원고만 `docs: AI Gateway API 경로 추적 한영 기고문 작성`으로 로컬 커밋한다.
