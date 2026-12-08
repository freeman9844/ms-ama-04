# README·비즈니스 케이스 논지 정렬 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** README와 `docs/business-case.md`를 발표 장표 3·5·37장의 논지("은행·카드만으로는 부족해, 마켓 셀러 데이터로 심사한다", "네 가지 한계가 이 시스템의 요구사항이 되었다")에 맞춘다.

**Architecture:** 문서만 바꾼다. 상세 문서(`docs/business-case.md`)를 먼저 장표 구조로 고치고, README는 그 요약과 링크를 둔다. 기존 수치·앵커는 그대로 둔다.

**Tech Stack:** Markdown(GFM), `pytest tests/docs`(링크·앵커·README 200줄 검사).

**Spec:** `docs/superpowers/specs/2026-12-08-business-case-thesis-design.md`

## Global Constraints

- 수치는 장표·기존 문서와 같은 값만 쓴다: $6,000, $3,500/건, $1.04/건, p95 3.5분(46/48, `load-20261130104720`), 근거 sol 100%·검토 94.1%(n=17, `job-eval-vt80bia`), 어려운 적요 22.2%→84.7%, 리드 평균 67.9일(`usd-lead-20261202113554`), PII 0/463.
- 48시간·60% 절감·100bp는 원문 사업 목표이며 "미검증" 표시를 유지한다. 목표 달성 주장 금지.
- 마켓 협업·데이터 제공 계약은 "사업 모델 가정, 데모는 합성 Mock API"로 명시한다.
- 기존 제목 유지: `## 문제와 이해관계자`, `## 사업 대안 비교`, `## 파일럿에서 잴 것`, `### 마켓 자료만 바꾸는 합성 짝비교`.
- GFM 표 안 리터럴 `|`는 `\|`, 범위 물결표는 `\~`.
- README는 200줄 이하.

## Review Focus

- 새 문장이 마켓 제휴가 이미 성사된 것처럼 읽히는지 — "가정"·"Mock API" 표기가 README 절과 상세 문서 양쪽에 있어야 한다(Task 1·2 Step 확인 grep).
- 새 앵커 링크(`#세-주체의-가치제언`, `#문제와-이해관계자`) 오타 — `test_anchor_links_resolve`가 잡는다.
- 표 안 범위 물결표(`6\~12개월` 등) 미이스케이프로 취소선 렌더 — Task별 grep 확인.
- README 첫 문단에서 기존 단서(46/48 도달, fail-closed, 목표 달성 아님)가 빠지는 것 — Task 2 grep 확인.
- 이해관계자 표의 장 번호 참조가 README 독자에게 무의미 — 상세 문서 표에는 장 번호 대신 문서 절 링크를 쓴다.

---

### Task 1: `docs/business-case.md` 논지·한계·세 주체 가치

**Files:**
- Modify: `docs/business-case.md:1-11`(머리말, 문제와 이해관계자), `docs/business-case.md:59`(사업 대안 비교 뒤에 새 절 삽입)
- Test: `tests/docs/test_docs.py`(기존)

**Interfaces:**
- Produces: 앵커 `docs/business-case.md#문제와-이해관계자`(유지), `docs/business-case.md#세-주체의-가치제언`(신규, 제목 `## 세 주체의 가치(제언)`). Task 2가 링크한다.

- [ ] **Step 1: 머리말에 논지 한 줄 추가** — 첫 문단 앞에 "**논지:** 은행·카드만으로는 부족해, 마켓 셀러 데이터로 심사한다. 속도·원가 자동화는 소액 심사를 가능하게 하는 수단이다."
- [ ] **Step 2: `## 문제와 이해관계자` 재구성** — 순서: (a) 논지 문단(대상을 마켓 셀러로 좁힌 이유 4개: 디지털 기록, 은행만 보면 우량 탈락·위험 통과, 데이터 제공 주체가 분명, 지표는 결정론 코드), (b) `### 데이터: 은행·카드만으로는 부족하다` 표(열: 데이터 / 보여주는 것 / 한계 또는 강점 / AMALend 사용처, 행: 은행·카드 거래(기존) · 마켓 정산 원장(PG) · 마켓 판매 성과 — 장표 3장 값), (c) 사업 모델 가정 한 줄, (d) `### 네 가지 한계가 요구사항이 되었다` 표(열: 한계 / 현행 / 요구사항, 행: 1 평가 데이터(핵심) · 2 통제·동의 공백 · 3 소액 심사 속도(2주 → 48시간 목표) · 4 소액 원가(실현 제약) — 장표 5장 값), (e) `### 이해관계자` 표(열: 이해관계자 / 질문 / 답하는 곳(문서 링크), 6행: CBO·CRO·심사역·감사·규제·마켓플레이스(데이터 제휴)·운영 책임자), (f) 기존 경영진 후원자(ADR-003)·제약(ADR-002) 문장 보존.
- [ ] **Step 3: `## 세 주체의 가치(제언)` 절 삽입** — `## 사업 대안 비교` 끝 권고 문단 뒤, `## 파일럿에서 잴 것` 앞. 첫 줄에 "아래 이점은 사업 가설이다. 협업 조건·수익 배분·대출 자금 주체·일정·예산은 합의가 필요하다." 표(열: 주체 / 얻는 이점(가설) / 내놓는 것 / 이미 보인 증거(합성)) 3행: 마켓 셀러 · 마켓플레이스 · AMALend(장표 37장 값). 증거 칸에서 `[합성 짝비교](#마켓-자료만-바꾸는-합성-짝비교)`로 연결. 끝에 선순환 한 줄.
- [ ] **Step 4: 확인**

Run: `..\..\ama-agent-04\.venv\Scripts\python.exe -m pytest tests/docs -q`
Expected: 전부 PASS.
Run: `Select-String docs\business-case.md -Pattern 'Mock API','가설','세 주체의 가치'` — 각 1건 이상.

- [ ] **Step 5: Commit** — `git add docs/business-case.md docs/superpowers/specs/2026-12-08-business-case-thesis-design.md docs/superpowers/plans/2026-12-08-business-case-thesis.md`, 메시지 `docs(business-case): 마켓 셀러 데이터 논지와 네 가지 한계로 재구성`(트레일러 포함).

### Task 2: README 첫 문단·`## 비즈니스 케이스` 절·문서 지도

**Files:**
- Modify: `README.md:3`(첫 문단), `README.md:6` 뒤(새 절, `## 아키텍처 한눈에` 앞), 문서 지도의 비즈니스 케이스 행
- Test: `tests/docs/test_docs.py`(기존)

**Interfaces:**
- Consumes: Task 1의 앵커 `docs/business-case.md#문제와-이해관계자`, `docs/business-case.md#세-주체의-가치제언`.

- [ ] **Step 1: 첫 문단 재작성** — 첫 문장: Case Study 18 캡스톤 데모이며 은행·카드 기록만으로는 대출이 어려운 소규모 마켓 셀러를 동의받은 4종 데이터(은행·세무 + PG 정산 원장·마켓 판매 성과)로 심사하는 에이전트 시스템을 Azure Korea Central에 구축했다. 둘째 문장: 2주 → 48시간은 소액($6,000) 심사를 가능하게 하는 수단. 이후 기존 p95 3.5분·46/48·fail-closed·목표 달성 아님·에이전트/정책 엔진/심사역 역할·Mock API 문장 유지.
- [ ] **Step 2: `## 비즈니스 케이스` 절 추가** — 논지 굵게 한 줄 + 설명 1~2줄, 표(열: 한계 / 지금은 / 그래서 시스템은, 4행: 평가 데이터(핵심) · 통제·동의 · 소액 심사 속도 · 소액 원가), 마지막 줄에 "마켓 협업은 사업 모델 가정이고 데모는 합성 Mock API다. 자세히: [비즈니스 케이스](docs/business-case.md#문제와-이해관계자) · [세 주체의 가치](docs/business-case.md#세-주체의-가치제언)". 12줄 안팎.
- [ ] **Step 3: 문서 지도 행 갱신** — 내용 칸: "마켓 셀러 데이터 논지·네 가지 한계와 요구사항, 이해관계자·사업 목표와 데모 측정값 대조, 단위 경제, 사업 대안, 세 주체 가치, 파일럿 지표".
- [ ] **Step 4: 확인**

Run: `..\..\ama-agent-04\.venv\Scripts\python.exe -m pytest tests/docs -q`
Expected: 전부 PASS(README ≤200줄 포함).
Run: `Select-String README.md -Pattern '46건','fail-closed','목표 달성','Mock API','## 비즈니스 케이스'` — 각 1건 이상.

- [ ] **Step 5: Commit·PR** — `git add README.md`, 메시지 `docs(readme): 비즈니스 케이스를 마켓 셀러 데이터 논지로 정렬`(트레일러 포함). freeman9844 토큰으로 push, PR 생성. 머지는 사용자에게 따로 묻는다.
