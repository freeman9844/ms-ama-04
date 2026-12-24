# Foundry 삭제 대상 사전 기록 기고문 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 에이전트 응답이 없어도 삭제 대상을 식별할 수 있는 호출 순서를 영문 LinkedIn 원고와 한글 검토본으로 설명한다.

**Architecture:** 실제 실패와 사후 탐색의 한계에서 출발해 사전 등록으로 바꾼 흐름을 전후 순서도로 보여 준다. 중단 지점별 복구 표로 독자가 자신의 설계를 점검하도록 한다.

**Tech Stack:** Markdown, Microsoft Foundry Code Interpreter, Structured Inputs, Azure Cosmos DB, pytest

**Spec:** [승인된 기고문 설계](../specs/2026-12-24-foundry-deletion-article-design.md)

## Global Constraints

- 영문 1,000~1,300단어. 두 언어 모두 프로젝트 식별자나 내부 운영 절차 없이 읽히게 쓴다.
- 기존 글·코드·배포는 변경하지 않으며 외부에 게시하지 않는다. README에는 두 링크만 추가한다.

## Review Focus

- 424는 오류 응답이다. 응답 유실이나 컨테이너 생성 자체가 관측된 것은 아니다.
- 서로 다른 시험의 목록 지연과 개별 조회에 따른 만료 연장을 구분한다.
- 사전 기록 실패 시 데이터를 보내지 않는다. ETag가 서비스 간 원자성을 제공하지 않는다.
- ID 기록은 삭제 완료가 아니다. 확인 불가 상태와 실행 중인 작업을 구분한다.
- 30분은 유예 설정, 20초는 한 번의 관측이다. 성능 개선 배수로 쓰지 않는다.

---

### Task 1: 한영 원고와 문서 색인

**Files:** `docs/foundry-deletion.en.md`, `docs/foundry-deletion.md` 생성, `README.md` 수정, `tests/docs/test_docs.py` 실행.

**Interfaces:** 설계에서 연결한 장애·실험·구현 기록을 입력으로 삼는다. 두 문서는 서로 연결하며 각자 독립적으로 읽혀야 한다.

- [x] **1.** 영문 원고에 424와 성공한 재시도, 목록 16건과 이후 5분 조회 사례, `{{container_id}}` 지정과 입력 누락 시 400, 선생성의 부담을 연결한다.
- [x] **2.** 한글 검토본에서 같은 사건과 그림, 등록 전·등록 실패·전송 후·삭제 확인 실패의 결과를 자연스럽게 옮긴다.
- [x] **3.** `python -m pytest tests\docs\test_docs.py -k test_readme_links_every_hub_doc -q`에서 신규 원고 둘이 미연결로 잡히는지 확인한다.
- [x] **4.** README의 기존 기고문 목록에 두 언어 링크를 한 줄로 추가한다.
- [x] **5.** `python -m pytest tests\docs\test_docs.py -k "foundry-deletion or readme" -q`에서 실패가 없어야 한다.
- [x] **6.** 영문 본문 단어 수를 확인하고 두 원고의 다섯 검토 항목을 설계의 원자료와 대조한다. 미리 보기 제약, 별도 확인 절차, 물리적 삭제 보장이 아님을 확인한다.
