# 평가표 기준 보강(C1·B4·C2·B6) 실행 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 문서에는 있지만 장표·질의응답 준비에 드러나지 않은 근거를 꺼내서 C1·B4·C2·B6 점수를 회수한다.

**Architecture:** 장 수와 장 순서는 그대로 둔다. `capstone-pitch.yaml`의 기존 장 세 곳 이상에 수치를 넣거나 문구를 덜어내고, `qa-bank.md`에 질문 6개를 더한다. 검증은 기존 `tests/docs` 스펙 테스트와 렌더 시각 QA로 한다.

**Tech Stack:** YAML 장표 스펙(`pitchdeck`), pytest, msdeck render, Markdown

**Spec:** `docs/superpowers/specs/2026-12-24-rubric-gap-fixes-design.md`

## Global Constraints

- 장 수·순서는 바꾸지 않는다(`test_main_order_and_acts`의 `MAIN_ORDER` 유지, 본편 47장).
- 본편 시간은 57\~60분이다. 현재 59분 39초라 여유가 21초뿐이므로 노트 글자는 순증 0을 목표로 한다. 늘린 만큼 같은 막의 다른 장에서 줄인다.
- 막별 시간은 목표 ±60초를 지킨다(1막 8.5, 2막 5, 3막 17, 4막 23, 5막 6.5분).
- 본편 content 장의 글자 수는 200\~500자다(`test_content_density`).
- 본편의 `$`·`%` 수치는 모두 `FIGURE_SOURCES` 문서에 있어야 한다(`test_main_figures_come_from_sources`). 3억\~5억 달러와 $3M\~5M은 `docs/business-case.md`에 있다.
- 3억\~5억 달러 옆에는 반드시 "사업 계획 수치"이고 데모로 검증하지 않았다는 단서를 붙인다.
- `ms-tech-summary` 장은 건드리지 않는다.
- YAML은 CRLF와 BOM 없는 UTF-8이다. 바이트 단위 치환으로 고치고, 치환 횟수가 1인지 assert한다.
- 문서 표 안의 범위 물결은 `\~`, 파이프는 `\|`로 이스케이프한다.
- 커밋 트레일러: `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`, `Copilot-Session: 05f1ca1b-6073-417d-bfb1-6b546f82cb58`

## Review Focus

1. 노트를 보강하면 본편이 60분을 넘는다. 매 Task 끝에 `test_timing_targets`가 통과해야 한다.
2. 수치를 넣으면 장이 500자를 넘거나, 렌더에서 글자가 넘치고 잘린다. 바뀐 장은 PNG로 직접 확인한다.
3. Q&A 답의 수치가 저장소 문서와 다르다. 모든 수치에 문서 경로를 붙이고, 원문과 대조한다.
4. 3억\~5억 달러가 단서 없이 장에 나온다. 테스트로 고정한다(Task 1).
5. 부록 Q&A 장(`ap-*`)의 쪽 번호와 대응표가 어긋난다. `test_table_page_refs`·`test_closing_rubric_refs`·`test_appendix_inline_refs`가 통과해야 한다.

---

### Task 1: C1 — 걸린 가치와 무대응 비용을 본편에 수치로

**Files:**
- Modify: `docs/deck/capstone-pitch.yaml` — `why-now`(233행\~), `lender-value`(1537행\~)
- Test: `tests/docs/test_capstone_pitch.py`

**Interfaces:**
- Consumes: 기존 헬퍼 `load()`, `split()`, `surface()`, `notes_body()`
- Produces: 없음

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_value_at_stake_on_main_with_caveat():
    slides = {s["id"]: s for s in load()["slides"]}
    text = " ".join(surface(slides["why-now"]) + surface(slides["lender-value"]))
    assert "3억" in text and "$3M" in text
    assert "사업 계획" in text and "검증" in text
    assert "$300M" in notes_body(slides["lender-value"]) or "$300M" in notes_body(slides["why-now"])
```

- [ ] **Step 2: 실행해 실패 확인**

Run: `python -m pytest tests/docs/test_capstone_pitch.py::test_value_at_stake_on_main_with_caveat -q`
Expected: FAIL (`"3억" in text`)

- [ ] **Step 3: 장 수정**

`why-now`의 "기다리는 동안의 비용" 영역에 무대응 비용을 넣는다. 예: 상자 항목이나 리드 한 줄로 "놓치는 기회: 자산 3억\~5억 달러 · 신용비용 연 $3M\~5M(사업 계획 수치, 데모 검증 아님)". `lender-value`에는 걸린 가치를 타일 라벨이나 steps 마지막 항목에 짧게 연결한다. 기존 4개 타일 중 "승인 확대" 타일은 `test_approval_expansion_counts_only_changed_opportunity_scenes`가 고정하므로 값을 바꾸지 않는다. 노트에는 산식 "$300M\~500M × 1%"와 단서를 한 문장 넣고, 같은 막에서 같은 분량을 줄인다.

- [ ] **Step 4: 테스트 실행**

Run: `python -m pytest tests/docs -q`
Expected: 전부 PASS (`test_content_density`, `test_timing_targets`, `test_main_figures_come_from_sources` 포함)

- [ ] **Step 5: 빌드·렌더 확인**

Run: `$env:PYTHONPATH='docs\deck\tools'; python -m pitchdeck docs/deck/capstone-pitch.yaml`. 그다음 msdeck render로 `why-now`·`lender-value` PNG를 연다.
Expected: 글자가 넘치거나 잘리지 않고, 단서가 읽히는 크기다.

- [ ] **Step 6: 커밋** — `docs(deck): 걸린 가치·무대응 비용을 본편에 수치로(C1)`

### Task 2: B6 — 과밀 장 덜어내기

**Files:**
- Modify: `docs/deck/capstone-pitch.yaml` — `three-parties`(1649행\~)와 추가 1\~2장(후보 `adoption` 1709행\~, `agents` 403행\~, `journey` 367행\~)

**Interfaces:**
- Consumes: 없음
- Produces: 없음

- [ ] **Step 1: 대상 선정** — Task 1 빌드 렌더에서 후보 장을 보고, 블록이 4개 이상이거나 글자가 빽빽한 장을 1\~2개 고른다. 고른 이유를 커밋 메시지에 한 줄씩 적는다.
- [ ] **Step 2: 덜어내기** — `three-parties`는 마지막 "AMALend의 자리" 상자나 tiles 중 하나를 다른 블록에 합쳐 블록 수를 줄인다. 덜어낸 사실은 그 장 노트로 옮긴다. `journey`를 고르면 `test_journey_policy_before_opinion`의 순서(④ 정책 판정이 ⑤ 심사 의견보다 앞)를 지킨다.
- [ ] **Step 3: 테스트** — `python -m pytest tests/docs -q`, 전부 PASS
- [ ] **Step 4: 빌드·렌더 QA** — 바뀐 장의 PNG에서 빈 사분면이 없는지, 카드 높이가 같은지, 한국어 줄바꿈이 고아 줄 없이 되는지 확인한다.
- [ ] **Step 5: 커밋** — `docs(deck): 과밀 장 덜어내기(B6)`

### Task 3: B4·C2 — `qa-bank.md` 갱신

**Files:**
- Modify: `docs/demo/qa-bank.md`
- 필요 시 Modify: `docs/deck/capstone-pitch.yaml`의 부록 Q&A 장(질의응답 요지 노트)

**Interfaces:**
- Consumes: 없음
- Produces: 없음

- [ ] **Step 1: 질문 추가** — 기존 절 아래에 형식(결론 → 근거 → 아는 것·가정·모르는 것 또는 약점 → 다음 검증)을 그대로 따른다. 수치에는 문서 경로를 붙인다.
  - Q19(아키텍처): 키 없는 인증과 권한 분리. 근거는 `docs/agents.md` "실행 ID", `infra/worker-data-grants.json`, `docs/runbook/deploy-history.md`의 2026-12-24 항목(PR #170·#172·#173)이다.
  - Q20(아키텍처): 공개 진입점 보호. 근거는 `docs/adr/ADR-011-appgw-waf-entry.md`, `docs/security/threat-model.md`의 Bot Manager 1.1·HTTP DDoS 1.0 활성화, 그리고 IP 규칙·자체 서명 인증서 상태(`limitations.md`)다.
  - Q21(아키텍처): 왜 gpt-5.6-sol·luna인가. 근거는 `docs/adr/ADR-002-model-deployment.md`와 `docs/evidence.md`(gpt-6-luna 1라운드 근거 0.8235, 기준 1.0 미달)이고, `docs/agents.md`의 심사·조기경보 실측과 단가 차이도 함께 든다.
  - Q22(아키텍처): SRE Agent가 하는 일과 하지 않는 일. 근거는 장표 `sre-agent` 노트와 런북이다.
  - Q23(사업 성과): 3억\~5억 달러의 출처. 근거는 `docs/business-case.md`의 63·77·85·86행이다. 원문 사업 계획 수치이고 측정 범위 밖이라는 점을 밝힌다.
  - Q24(모를 때 바로 앞): 가장 약한 곳과 다시 한다면 바꿀 점. 근거는 `docs/limitations.md`와 ADR 재검토 기준이다. 버린 대안(Durable Functions, Standard 등급, LLM 판정)을 한 줄씩 넣는다.
- [ ] **Step 2: 기존 답 점검** — Q1\~Q18 중 12-21 이후 바뀐 사실(예: Q15의 권한 체계)만 고친다.
- [ ] **Step 3: 이력** — "이력" 절 맨 위에 `2026-12-24` 항목을 추가한다(Q19\~Q24 추가와 수정한 Q 번호).
- [ ] **Step 4: 부록 대응** — 부록 Q&A 장의 질의응답 요지 노트에 새 질문 요지가 필요하면 한 줄씩 보탠다. 장 수는 늘리지 않는다.
- [ ] **Step 5: 검증** — `python -m pytest tests/docs -q`가 PASS여야 한다. 링크는 상대 경로가 실제 파일을 가리키는지 확인한다.
- [ ] **Step 6: 커밋** — `docs(demo): Q&A 은행에 Q19~Q24 추가(B4·C2)`

### Task 4: 마무리 — PR·병합

- [ ] **Step 1:** 최종 빌드로 pptx와 `docs/deck/capstone.script.md`를 다시 만들고 함께 커밋한다. 본편 시간을 기록해 둔다.
- [ ] **Step 2:** push(`$env:GH_TOKEN = gh auth token -u freeman9844`, `git -c credential.helper= -c "credential.helper=!gh auth git-credential" push`) → `gh pr create -R freeman9844/ms-ama-04` → CI 통과 → squash merge
- [ ] **Step 3:** 추적하지 않는 파일(`ama-origin.md`, `ama-rubric-01.md`, `checklist01*.md`, `memory261105.md`, `docs/deck/capstone-pitch-1222.pptx`, `'2026-12-23']`)이 커밋에 들어가지 않았는지 확인한다.
