# 묶음 B 문서 정합성 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 문서가 코드·최신 측정과 어긋난 곳을 사실대로 맞춘다.

**Architecture:** 문서만 고친다. 각 수치·근거 줄은 아래에 확인해 둔 값을 옮기고, 검증은 기존 문서 테스트(`tests/docs/test_docs.py`: 상대 링크·앵커·저장소 경로 존재)와 잔재 검색으로 한다.

**Tech Stack:** Markdown(GFM), pytest.

**Spec:** `docs/superpowers/specs/2026-12-10-docs-consistency-design.md`

## Global Constraints

- 코드·인프라·장표(`docs/deck/**`)·과거 계획·설계(`docs/superpowers/**`, 이번 spec·plan 제외)는 바꾸지 않는다.
- 날짜가 붙은 이력 서술("(이력)", 회차별 기록)은 지우지 않는다. 현재 서술만 고친다.
- 범위 `~`는 `\~`, 표 셀 안 `|`는 `\|`.
- TL(`docs/thought-leadership.md`·`.en.md`)은 KO·EN을 같은 커밋에서 함께 고친다.
- 검증 명령: `..\..\ama-agent-04\.venv\Scripts\python.exe -m pytest tests/docs -q -p no:cacheprovider` (워크트리 루트, `$env:PYTHONPATH="$PWD\src"`).

## 확인해 둔 사실

- 동의 범위: `CONSENT_SCOPES = ("account", "tax", "pg", "marketplace")`(`src/orchestrator/journey/models.py:25`), 한 토큰으로 함께 발급(`src/orchestrator/journey/activities.py:247-249`).
- 범위 강제: 토큰 검증이 범위 밖이면 `ConsentError("scope")`(`src/mockapis/consent.py:71-72`), Mock API가 403 `scope`로 응답(`src/mockapis/app.py:88-89`). 데이터 수집은 동의하지 않은 원천을 열지 않고(`consented`, `src/agents/data_assembly.py:90-91`) 401·403을 `consent_rejected`로 기록(`:101`). `scope_not_consented`는 코드에 없다.
- 업종 공정성 "세 회차 합산 144건 17.4%p"의 회차: `load-20261130104720`·`load-20261208180755`·`load-20261209004615`(패션의류 5/23 = 21.7%, 리빙 9/23 = 39.1%).
- 매개 분석 "12월 세 회차"의 회차: `load-20261208173750`(배포 실수로 무효)·`load-20261208180755`·`load-20261209004615`. 무효 회차를 빼도 결론 같음(가능도비 p = 0.34, 층화 순열 p = 0.40).
- 12/09 부하 리포트 표기: 에이전트 단계 성공률 `98.97% (ok 96/97, degraded 0, failed 1)`, 첫 시도 통과 47/48, 심사역 도달 48/48(`ops/reports/load-20261209004615/report.md:10,21`).
- 게이트웨이 비용 차이: `gpt-5.4` 48건 두 시험 $0.0589(직접) → $0.0939(게이트웨이), 게이트웨이만 바꾼 통제 실험 아님(TL KO `:187`).
- USD 균형 48건 성공 평가 평균 $0.1616은 직전 $0.2007 대비 약 19% 감소(TL EN `:188` "down ~19%").

## Review Focus

1. 바꾼 근거 경로·줄 번호가 실제 파일을 가리키지 않음 → `test_repo_paths_exist`가 잡는다(Task 1·2 검증).
2. 두 종류의 "세 회차"(합산 144건 vs 매개 분석)를 서로 바꿔 적음 → 위 "확인해 둔 사실"의 회차 목록과 대조(Task 2 Step 3).
3. 이력 단락을 현재 값으로 덮어씀 → 각 Task의 diff 검토에서 "(이력)"·날짜 붙은 줄이 지워지지 않았는지 확인.
4. KO·EN TL이 다시 어긋남 → Task 2 Step 4에서 두 파일 같은 자리 대조.
5. 표 셀에 넣은 문구의 `|`·`~` 미이스케이프로 표 깨짐 → `test_recording_docs_escape_range_tildes`는 녹화 문서만 보므로 바꾼 표 행을 직접 확인.

---

### Task 1: 동의 범위 서술을 코드에 맞춘다

**Files:**
- Modify: `docs/limitations.md:130`
- Modify: `docs/security/threat-model.md:134,155,163,164`
- Modify: `docs/demo/qa-bank.md:50-51`

- [ ] **Step 1: 잔재 확인(RED)** — `rg -n "scope_not_consented|세 범위|models.py:12|activities.py:176|consent.py:66|data_assembly.py:255" docs/limitations.md docs/security/threat-model.md docs/demo/qa-bank.md` → 일치가 있어야 한다.
- [ ] **Step 2: 고친다**
  - 범위는 "계좌·세무·PG·마켓플레이스 4개 범위", 발급은 "한 토큰으로 함께".
  - 강제 서술은 "범위 밖 요청은 Mock API가 403 `scope`로 거부하고, 데이터 수집은 동의하지 않은 원천을 열지 않으며 거부를 `consent_rejected`로 기록한다".
  - 근거 경로는 "확인해 둔 사실"의 줄로 바꾼다. `limitations.md:130`의 `docs/security/threat-model.md:120`(데이터 목록 행이라 무관)은 `docs/security/threat-model.md`의 "목적별 범위 동의" 항목(현재 `:155`)으로 바꾼다.
  - qa-bank Q6 결론은 "네 범위에 모두 동의해야 신청할 수 있어"로.
- [ ] **Step 3: 검증(GREEN)** — Step 1 검색 결과 0건, 검증 명령 통과.
- [ ] **Step 4: 커밋** — `docs: 동의 범위를 4개(마켓플레이스 포함)로 바로잡고 범위 강제 근거 갱신`

### Task 2: 낡은 수치·모호한 회차·문서 간 어긋남

**Files:**
- Modify: `README.md:73`, `docs/demo/fallback.md:70`, `docs/demo/qa-bank.md:25,44`, `docs/runbook/deploy-history.md:1513`
- Modify: `docs/thought-leadership.md:189,191,224,228`, `docs/thought-leadership.en.md:223,227`
- Modify: `docs/limitations.md:14,60`

- [ ] **Step 1: 잔재 확인(RED)** — 다음이 모두 일치해야 한다: `README.md`의 `발행본 v1.2`, `fallback.md`의 `load-20261130104720`, `deploy-history.md`의 `보고서 표기 99.0%`, `qa-bank.md:25`의 `2026-11-30 \`ops/reports/load-20261130104720`, `limitations.md:60`의 `집단별 영향(업종·플랫폼·셀러 규모)은 측정하지 않았다`.
- [ ] **Step 2: 수치를 고친다**
  - README: `발행본 v1.3`.
  - fallback: 부하 리포트를 `ops/reports/load-20261209004615/report.md`로.
  - qa-bank:25: 최신 회차(2026-12-09, `load-20261209004615`)는 검토 반려 1건이 재시도에서 통과해 의견 없이 끝난 신청이 없었고(심사역 도달 48/48), 11/30 회차에서는 검토를 끝내 통과하지 못한 2건이 `failed`로 끝났다(fail-closed)는 순서로. 11/30 근거 경로는 유지.
  - deploy-history:1513: `보고서 표기 99.0%, ` 삭제(리포트가 98.97%로 표기).
- [ ] **Step 3: 회차를 명시한다**
  - 합산 144건 서술(qa-bank:44, TL KO `:224` 표 셀·`:228`, EN `:223`·`:227`)에 세 회차 ID를 적는다. 표 셀은 날짜 약칭(11/30·12/08 `180755`·12/09)으로 짧게, 본문은 전체 ID.
  - "12월 세 회차" 매개 분석 서술(qa-bank:44, TL KO `:224`·`:228`, EN `:223`·`:227`)에는 세 회차 ID와 "무효 회차 `load-20261208173750`을 빼도 결론 같음(p = 0.34·0.40)"을 본문에만 더한다(표 셀은 "무효 회차 제외 시도 동일"만).
- [ ] **Step 4: KO·EN과 한계 문서를 맞춘다**
  - TL KO `:189`: `$0.1616으로 오히려 줄었으나` → `$0.1616으로 약 19% 줄었으나`.
  - TL KO `:191`: `건당 몇 센트의 59%는` → `건당 몇 센트가 59% 늘어난 것은`(EN "A 59% increase on a few cents"와 같은 뜻).
  - limitations:14: `직접 호출 대비 건당 AI 비용이 약 59% 늘었다` → `11월 \`gpt-5.4\` 48건 두 시험에서 건당 AI 비용이 직접 호출 $0.0589, 게이트웨이 경유 $0.0939(약 59% 차이)였다. 게이트웨이만 바꾼 통제 실험은 아니다`(ADR-010 링크 유지).
  - limitations:60: `집단별 영향(업종·플랫폼·셀러 규모)은 측정하지 않았다.` → `이 규칙의 플랫폼·셀러 규모별 영향은 따로 측정하지 않았다. 업종·지역·업력별 approve 격차는 부하 회차마다 잰다(아래 공정성 항목).`
- [ ] **Step 5: 검증(GREEN)** — Step 1 문자열 0건, KO·EN 같은 자리 대조, 검증 명령 통과.
- [ ] **Step 6: 커밋** — `docs: 최신 부하 회차 기준으로 수치 갱신, 공정성 회차 명시, TL KO·EN 정합`

### Task 3: 묶음 A 배포 기록

**Files:**
- Modify: `docs/runbook/deploy-history.md`(끝에 새 `## ` 절)

- [ ] **Step 1: 절을 더한다** — 제목 `## 2026-12-10 코드 정확성 묶음 A(PR #98)`. 기존 2026-12-09 절 형식(범위·배포 순서·끝 상태·되돌릴 때)을 따른다.
  - 범위: 예외 승인 금액 신청 금액 이하(`amount_exceeds_request`, 오케스트레이터 재검증은 `journey_version` 3 이상), 동의 요청 실패 정리·이벤트 순서, 스윕의 삭제 미완료 재시도(20회 상한)와 완료 표시 정리, `start_replay` 클레임 뒤 쓰기 `update_doc`. 설계 링크 `../superpowers/specs/2026-12-10-correctness-fixes-design.md`.
  - 배포 순서: `window open` → `ops deploy orchestrator`(`func-<접미사>`) → `ops smoke` `job-smoke-lifo4k5` 성공 → 콘솔 배포는 ACR 창이 닫혀 거부 → `window open --acr` → `ops deploy console`(`console:20261210043306`) → `ops smoke` `job-smoke-nbb2w13` 성공 → `window close`.
  - 끝 상태: 창 닫힘. WAF 운영자 IP 규칙 꺼짐 유지. App Gateway 실행 중(smoke가 시작).
  - 되돌릴 때: main `a43ad7d`에서 `ops deploy orchestrator`·`ops deploy console`. 되돌린 코드는 `journey_version` 3 인스턴스를 받아들이지만 신청 금액 상한을 검사하지 않으므로, 이 배포 뒤 상한 초과로 기록된 결정 시도가 있는 인스턴스는 재생이 달라질 수 있다. 처리 중인 예외 승인이 없을 때 되돌린다.
- [ ] **Step 2: 검증** — 검증 명령 통과.
- [ ] **Step 3: 커밋** — `docs(runbook): 묶음 A 배포 기록`
