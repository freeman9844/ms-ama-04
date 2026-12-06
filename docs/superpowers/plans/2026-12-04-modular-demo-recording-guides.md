# 개별 영상 녹화용 데모 가이드 (Modular Demo Recording Guides) 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 2분 제한을 없애고 시나리오별로 하나씩 독립 녹화할 수 있는 6개 개별 클립 가이드와 공통 준비 허브(`docs/demo/recording/`)를 작성하고, 문서 허브 테스트(`tests/docs/test_docs.py`)로 링크·구조 무결성을 고정한다.

**Architecture:** 기존 2분 라이브 대본(`docs/demo/demo-script.md`)과 `fallback.md`·`rehearsal-checklist.md`는 그대로 보존하고, `docs/demo/recording/` 아래에 공통 허브 `README.md`와 표준 7개 섹션 템플릿을 따르는 6개 클립 파일(`clip-01` \~ `clip-05`, `02b` 포함)을 신설한다. `tests/docs/test_docs.py`에는 `adr` 인덱스 검증과 동일한 패턴의 `test_recording_index_links_every_clip()` 및 클립 구조·안전 경고 검증을 추가한다.

**Tech Stack:** Markdown (GitHub Flavored Markdown), Python / pytest (`tests/docs/test_docs.py`)

**Spec:** `docs/superpowers/specs/2026-12-04-modular-demo-recording-guides-design.md`

## Global Constraints

- 모든 문서·커밋 설명은 한국어로 작성하되, 콘솔 UI 라벨·URL·규칙 코드·명령어·파일 경로는 영어 원문 그대로 유지한다(콘솔 USD 전용·영어 기본, `docs/adr/ADR-012-usd-only-english-i18n.md`).
- 영어 내레이션 대본/TTS 스크립트는 포함하지 않는다(화면 녹화·편집 절차 전용; 내레이션은 녹화 후 별도 작성).
- 기존 `docs/demo/demo-script.md`의 앵커(`#t-1일-전날`, `#사전-준비`, `#부록-질문이-나올-때-쓰는-보조-장면-2분-밖` 등)와 본문 구조는 깨뜨리지 않으며, 상단 도입부에 `recording/README.md` 교차 링크 1줄만 추가한다.
- 루트 `README.md`는 200줄 이하를 유지한다(`test_readme_is_an_entry_page`).
- 문서 내 백틱으로 감싼 저장소 경로는 `/` 구분자만 사용하고 실제로 존재하는 경로여야 한다(`test_repo_paths_exist`, `test_repo_paths_use_forward_slashes`).
- GitHub Markdown 렌더링 안전 규칙: 한 문단 안에 범위 물결표(`~`)가 2개 이상 나오면 취소선으로 렌더링되므로 범위 표기는 `\~`로 이스케이프한다. GFM 표 셀 안의 리터럴 파이프(`|`)는 백틱 안이라도 `\|`로 이스케이프한다.
- `/apply?applicant_id=<셀러 ID>` 신청 절차는 반드시 **필수 동의 체크박스 3개(`input.consent`)만 켜고**, 선택 체크박스 `#auto-adjust-consent input[name="auto_adjust"]`는 **꺼 둔 상태**로 `5000`·`6`을 제출한다(`src/console/templates/apply.html`).
- 모든 `clip-*.md`는 동일한 7개 `##` 헤딩 구조를 따른다:
  1. `## 1. 클립 개요`
  2. `## 2. 사전 조건 체크리스트`
  3. `## 3. 녹화 시작 상태`
  4. `## 4. 단계별 녹화 절차`
  5. `## 5. 화면 검증 체크포인트`
  6. `## 6. 녹화 후 정리 및 주의사항`
  7. `## 7. 막힐 때 대체 경로`

## Review Focus

- `docs/demo/recording/` 아래 새 `.md` 파일이 추가되었을 때 `test_readme_links_every_hub_doc()`가 루트 `README.md` 링크 누락으로 실패하지 않으면서도, `docs/demo/recording/README.md`에서 개별 클립 링크가 빠지면 즉시 실패해야 한다(Task 1 & Task 4 테스트로 고정).
- 신규 신청 절차(`/apply`)를 포함하는 클립(`clip-01`, `clip-02b`, `clip-03`)에서 선택 체크박스 `auto_adjust`를 끄라는 지시가 빠지면 특히 `seller-dailylook-01`(Clip 03)의 9주차 고객 응답 멈춤 시나리오가 깨진다(Task 4 테스트로 고정).
- Clip 05(`Expire now (demo)`) 가이드에 `L1`·`A1` 대상 실행 금지 및 고객 콘솔 `Consent management` 철회 금지 경고가 누락되면 다른 클립 사전 대출이 영구 손상된다(Task 4 테스트로 고정).
- 모든 클립 파일이 표준 7개 `##` 섹션 중 하나라도 빠뜨리거나 헤딩 번호가 어긋나면 `ui-demo` 녹화 실행 시 일관성이 깨진다(Task 4 테스트로 고정).
- GitHub Markdown에서 같은 문단에 이스케이프되지 않은 `~`가 2개 이상 들어가면 취소선으로 깨져 녹화 시간·시각 범위가 손상된다(Task 4 테스트로 고정).

---

## File Structure

- Modify: `tests/docs/test_docs.py` — `docs/demo/recording/` 허브 예외 등록, `test_recording_index_links_every_clip()` 및 최종 6개 클립 구조·안전 경고·GFM 안전 검사 추가.
- Modify: `docs/demo/demo-script.md` — 상단 도입부에 `[개별 영상 녹화 가이드](recording/README.md)` 교차 링크 1줄 추가(기존 앵커 보존).
- Create: `docs/demo/recording/README.md` — 공통 사전 준비(인프라·플래그·로그인·브라우저 설정), 6개 클립 인덱스 맵 표, 공통 안전·상태 관리 규칙, 공통 편집 컷 원칙.
- Create: `docs/demo/recording/clip-01-live-apply-opportunity.md` — Clip 01: `seller-snackbox-22` (Mapo Snack Box) 라이브 신청·기회 대조(R103→S003)·승인($5,000), ~60초 대기 컷, O1 대체.
- Create: `docs/demo/recording/clip-02-hidden-risk.md` — Clip 02: `seller-vitamin-27` (Ilsan Vitamin House, R2) 숨은 위험(Eligible→Refer R108·R112) + `Evidence transactions` + `Agent opinion` 보조 동선, R1/R3 대체.
- Create: `docs/demo/recording/clip-02b-dramatic-opportunity.md` — Clip 02b(선택): `seller-teahouse-24` (Boseong Tea House, O3) Ineligible(R004)→Refer(S005, $5,000) + 빈 `Reason` 에러 시연 후 승인.
- Create: `docs/demo/recording/clip-03-postloan-collections-approval.md` — Clip 03: `seller-dailylook-01` (Seongsu Daily Look, L1) 사전 신청·승인 완료 후 `/loans/<ID>`부터 녹화, 4/5/7주차 경보, 9주차 고객 콘솔 `Choose: Keep current schedule` 유지, `Continue replay`, 3회차 미납 추심 승인.
- Create: `docs/demo/recording/clip-04-agent-auto-send.md` — Clip 04: `seller-petcare-16` (Bundang Pet Care Shop, A1 기존 건 `app-20261203-3af8e2`) `missed_debit` 에이전트 자동 발송 조회.
- Create: `docs/demo/recording/clip-05-consent-expiry-deletion.md` — Clip 05: `Expire now (demo)` + `Deletion proof` `Complete` (Clip 01 라이브 건 또는 `seller-bakery-20` + 사전 증명 P).

---

### Task 1: 문서 허브 테스트 연동 및 공통 녹화 허브(`docs/demo/recording/README.md`) 구축

**Files:**
- Modify: `tests/docs/test_docs.py:125-155`
- Create: `docs/demo/recording/README.md`
- Modify: `docs/demo/demo-script.md:1-6`

**Interfaces:**
- Consumes: `docs/demo/demo-script.md`, `docs/demo/fallback.md`, `tests/docs/test_docs.py`의 `hub_docs()`, `links()`
- Produces:
  - `docs/demo/recording/README.md` (모든 `clip-*.md`를 등록할 `## 전체 클립 맵` 표와 공통 준비·안전·편집 규칙 섹션 앵커: `#공통-사전-준비`, `#공통-안전상태-관리-규칙`, `#공통-편집-컷-원칙`)
  - `tests/docs/test_docs.py::test_recording_index_links_every_clip`

- [ ] **Step 1: 실패하는 인덱스 검증 테스트 작성**

`tests/docs/test_docs.py`에 아래 2가지를 추가한다:
1. `test_readme_links_every_hub_doc()`에서 `docs/demo/recording` 폴더 하위 `.md`를 `adr`과 동일하게 루트 `README.md` 직접 링크 대상에서 제외한다(`p.parent.name not in {"adr", "recording"}`).
2. `test_adr_index_links_every_adr()` 바로 아래에 `test_recording_index_links_every_clip()`을 추가한다:

```python
def test_recording_index_links_every_clip():
    index = ROOT / "docs" / "demo" / "recording" / "README.md"
    assert index.is_file()
    linked = {(index.parent / t).resolve() for t in links(index)}
    assert {p.resolve() for p in index.parent.glob("clip-*.md")} <= linked
```

- [ ] **Step 2: 테스트가 실패하는지 확인**

Run: `pytest tests/docs/test_docs.py::test_recording_index_links_every_clip -v`
Expected: FAIL (`AssertionError` — `docs/demo/recording/README.md` 파일이 아직 존재하지 않음)

- [ ] **Step 3: `docs/demo/recording/README.md` 작성 및 `docs/demo/demo-script.md` 교차 링크 추가**

`docs/demo/recording/README.md`를 생성하고 스펙 섹션 6의 5개 파트를 빠짐없이 채운다:
1. **목적과 사용법:** 2분 제한 없음, 클립별 개별 녹화 후 영어 내레이션 별도 작업, USD 전용·영어 기본([ADR-012](../../adr/ADR-012-usd-only-english-i18n.md)), 판정 기준 `usd-v2`(`src/policy/rulesets/usd-v2.yaml`)·`tests/mockapis/test_usd_scenes.py`.
2. **`## 전체 클립 맵`:** 표 헤더(`클립`, `문서`, `대상 셀러`, `실행 방식`, `예상 녹화(대기 포함) / 편집 감각`, `상태 소모 여부`)를 만들고, Task 2·3에서 추가할 6개 클립 행을 넣을 자리 표시 안내 주석을 둔다(아직 없는 파일로 깨진 상대 링크를 넣지 않는다).
3. **`## 공통 사전 준비`:**
   - 인프라·플래그: `agw-amalend` `Running`, `USD_ORIGINATION_ENABLED=true`, WAF 허용 IP(`python -m ops waf ip-filter status`), `python -m ops smoke`, `python -m ops fault status`(`source: off`, `policy: off`) — 세부 명령은 `../demo-script.md#t-1일-전날`·`../demo-script.md#사전-준비` 교차 참조.
   - 콘솔 로그인: `/login` (`demo.officer` + `azd env get-value CONSOLE_DEMO_PASSWORD`), **로그인은 녹화 시작 전에 완료(비밀번호 노출 금지)**, 언어는 영어 기본 유지.
   - 녹화 브라우저 권장 설정(`ui-demo`·수동 공통): `1440×900` 또는 `1280×720` 16:9 뷰포트, 확대 100%, 북마크바·개발자 도구 숨김, 핵심 화면 2\~4초 정지.
4. **`## 공통 안전·상태 관리 규칙`:**
   - `/apply?applicant_id=<셀러 ID>` 신청 시 필수 동의 체크박스 3개(`input.consent`)만 켜고 선택 체크박스 `#auto-adjust-consent input[name="auto_adjust"]`는 **반드시 꺼 둠**(`5000`·`6`으로 `Apply`).
   - `L1`·`A1`에 `Expire now (demo)` 절대 금지.
   - 고객 콘솔 `Consent management` 동의 철회 사용 금지(`Closed (revoked)` 종료 방지).
   - `L1`·`A1` 생성·재생 전후 `ops eval`·`ops gateway probe` 금지(APIM 토큰 한도 경합 방지).
   - `A1` 재생성 및 `L1` 추심 발송 확인은 가급적 `08:00\~21:00(KST)` 내 수행.
   - `Awaiting officer` 건은 7일(168시간) 뒤 `Closed undecided`로 자동 종료됨(`../fallback.md` 참조).
5. **`## 공통 편집 컷 원칙`:** `[편집 컷]` 표기 구간(라이브 심사 ~60초, 26주 재생 대기)의 촬영·컷 기준과 컷 전후 1\~2초 여유 확보 요령.

이어서 `docs/demo/demo-script.md` 첫 문단 끝에 1줄 교차 링크를 추가한다:
`2분 제한 없이 시나리오별로 따로 녹화할 때는 [개별 영상 녹화 가이드](recording/README.md)를 씁니다.`

- [ ] **Step 4: 문서 테스트 통과 확인**

Run: `pytest tests/docs/test_docs.py -v`
Expected: PASS (모든 테스트 통과)

- [ ] **Step 5: 커밋**

```bash
git add tests/docs/test_docs.py docs/demo/recording/README.md docs/demo/demo-script.md
git commit -m "docs(demo): add modular recording guide hub and doc index test"
```

---

### Task 2: 여신 심사 클립 가이드 3종 작성 (`clip-01`, `clip-02`, `clip-02b`)

**Files:**
- Create: `docs/demo/recording/clip-01-live-apply-opportunity.md`
- Create: `docs/demo/recording/clip-02-hidden-risk.md`
- Create: `docs/demo/recording/clip-02b-dramatic-opportunity.md`
- Modify: `docs/demo/recording/README.md` (`## 전체 클립 맵` 표에 3개 행 추가)

**Interfaces:**
- Consumes: `docs/demo/recording/README.md` 앵커(`#공통-사전-준비`, `#공통-안전상태-관리-규칙`, `#공통-편집-컷-원칙`), `docs/demo/fallback.md` (`O1`, `R2`, `R1`, `R3`, `O3`), `src/console/templates/apply.html`, `detail.html`, `_decision.html`
- Produces:
  - `docs/demo/recording/clip-01-live-apply-opportunity.md`
  - `docs/demo/recording/clip-02-hidden-risk.md`
  - `docs/demo/recording/clip-02b-dramatic-opportunity.md`

- [ ] **Step 1: `clip-01-live-apply-opportunity.md` 작성**

표준 7개 `##` 섹션 템플릿으로 작성하고 아래 스펙 고정값을 모두 반영한다:
- **셀러·규칙:** `seller-snackbox-22` (Mapo Snack Box), `usd-v2`, `tests/mockapis/test_usd_scenes.py`. 은행만 `Refer to officer` (`R103` "Insufficient cash buffer", `cash_buffer_days < 10`) → 마켓·정산 반영 후 `Eligible` (`S003` "Fast, fully reconciled settlements offset a thin cash buffer", `pg_cash_conversion_days <= 10`).
- **녹화 절차 핵심:**
  1. 시작 URL: `/apply?applicant_id=seller-snackbox-22` (`Applying business`에 Mapo Snack Box 확인).
  2. `Consent to data use` 필수 체크박스 3개(`input.consent`) 모두 체크, `Requested amount (USD, $100–$10,000)` `5000`, `Loan term (months, 6–12)` `6` 확인. 선택 체크박스 `#auto-adjust-consent input[name="auto_adjust"]`는 **체크하지 않음**. `#apply-submit` (`Apply`) 클릭.
  3. `/apply/<새 ID>` 접수 화면에서 신청 ID 메모(2\~3초 정지).
  4. **`[편집 컷]`** 심사 처리 약 60초 대기(`Awaiting officer` 상태가 될 때까지; 이 구간은 편집에서 잘라냄).
  5. `/applications/<새 ID>`의 `#tab-policy-tab` (`Policy decision`) 탭에서 `usd-v2`, `Bank and tax records only` **Refer to officer** → `With settlement and marketplace data` **Eligible**, `Why the decision changed`와 `Seller data substitutions`의 `R103` → `S003` 대체 화면을 3\~4초씩 비춤.
  6. `#tab-decision-tab` (`Officer decision`) 탭 → `Approve` 라디오 선택, `Approved amount` `5000` 확인 → `Send decision` 클릭 → 큐 접수 안내 및 상태 `Approved` 반영 확인.
- **정리·대체:** 이 라이브 건 ID를 메모해 두면 [Clip 05](clip-05-consent-expiry-deletion.md) 동의 만료 대상으로 재사용 가능(단, 링크는 Task 3 이후 추가하거나 `../fallback.md`로 안내). 막히면 사전 건 **O1**(`app-20261125-5ea829`, 조회 전용)으로 대조 장면 대체.

- [ ] **Step 2: `clip-02-hidden-risk.md` 작성**

표준 7개 `##` 섹션 템플릿으로 작성하고 아래 스펙 고정값을 모두 반영한다:
- **셀러·규칙:** `seller-vitamin-27` (Ilsan Vitamin House, `R2`, 현재 ID `app-20261203-b91f8b` 또는 신규 신청). 은행만 `Eligible` → 마켓·정산 반영 후 `Refer to officer` (`R108` "Settlement deposits do not reconcile" 대사율 `0.9` 미만, `R112` "Settlements appear sold to an early-payout lender" 선정산 양도 흔적).
- **녹화 절차 핵심:**
  1. 시작 URL: `/applications/app-20261203-b91f8b` (또는 신규 생성 건). 조회 전용이므로 `Officer decision`에서 결정하지 않음.
  2. `#tab-policy-tab` (`Policy decision`) 탭에서 `Bank and tax records only` **Eligible** → `With settlement and marketplace data` **Refer to officer** 반전 및 `R108`·`R112` 사유 표를 3\~4초 비춤.
  3. `#tab-evidence-tab` (`Evidence transactions`) 탭으로 전환해 근거 거래 표(`Transaction ID`, `Date`, `Amount`, `Description`)의 거래 ID를 비춤.
  4. **보조 동선 및 빈 표 대비(설계자 결정 반영):** `#tab-opinion-tab` (`Agent opinion`) 탭의 `Claims and evidence` 표에서 클릭 가능한 `txn_id` 칩을 눌러 `Evidence transactions`로 이동하는 선택 동선을 병기하고, 만약 `Evidence transactions`가 비어 있을 경우 `#tab-opinion-tab` 또는 `#tab-cashflow-tab` (`Cash flow`)의 `Settlement reconciliation` 카드로 대체하는 안내를 포함한다.
- **대체 후보:**
  - `seller-toyland-26` (`R1`, `app-20261203-fb87d3`): `R111` 주문 취소율 8% 초과(`mkt_cancel_rate_90d > 0.08`).
  - `seller-golfgear-28` (`R3`, `app-20261203-ec79d8`): `R113` 광고비 상계 3%p 이상 증가(`pg_offset_rate_trend_pp > 3.0`).

- [ ] **Step 3: `clip-02b-dramatic-opportunity.md` 작성**

표준 7개 `##` 섹션 템플릿으로 작성하고 아래 스펙 고정값을 모두 반영한다:
- **셀러·규칙:** `seller-teahouse-24` (Boseong Tea House, `O3`, 현재 ID `app-20261203-27598c`, **1회성 결정**). 은행만 `Ineligible` (`R004`: `tax_bank_match_ratio < 0.5`, 세무 신고 매출이 은행 매출의 절반 미만) → 마켓·정산 반영 후 `Refer to officer` (`S005`: 정산 원장이 신고 누락 매출을 확인, 정책 한도 `$5,000`).
- **녹화 절차 핵심:**
  1. 시작 URL: `/applications/app-20261203-27598c` (`Awaiting officer` 상태 사전 확인).
  2. `#tab-policy-tab` (`Policy decision`) 탭에서 `Ineligible` (`R004`) → `Refer to officer` (`S005`, 한도 `$5,000`) 전환 강조(3\~4초).
  3. `#tab-decision-tab` (`Officer decision`) 탭 → `Approve` 선택, `Approved amount` `5000` 입력.
  4. **음수 검증 시연 (`Reason` 필수 에러 노출):** `textarea[name="reason"]`을 비운 상태로 `Send decision` 1회 클릭 → 콘솔 검증 에러(`p.error[role="alert"]`, `Enter a reason.`)가 화면에 뜬 상태를 2\~3초 정지해 녹화(빈 사유 제출은 1회용 결정을 소모하지 않음).
  5. 이어서 `Reason`에 사유 한 줄(예: `Settlement ledger verifies under-reported tax revenue (S005)`)을 입력하고 다시 `Send decision` 클릭 → 정상 승인 접수 확인.
- **재생성·주의:** 결정 소모 뒤 재촬영 시 `/apply?applicant_id=seller-teahouse-24`에서 필수 체크박스 3개만 켜고(`auto_adjust` 체크박스 **끄기**) `5000`·`6`으로 새로 신청.

- [ ] **Step 4: `docs/demo/recording/README.md` 클립 맵에 3개 행 추가 및 테스트 실행**

`docs/demo/recording/README.md`의 `## 전체 클립 맵` 표에 `clip-01-live-apply-opportunity.md`, `clip-02-hidden-risk.md`, `clip-02b-dramatic-opportunity.md` 3개 행을 링크로 추가한 뒤 문서 테스트를 실행한다.

Run: `pytest tests/docs/test_docs.py -v`
Expected: PASS (신규 3개 파일의 상대 링크·앵커·저장소 경로·인덱스 링크 모두 통과)

- [ ] **Step 5: 커밋**

```bash
git add docs/demo/recording/README.md docs/demo/recording/clip-01-live-apply-opportunity.md docs/demo/recording/clip-02-hidden-risk.md docs/demo/recording/clip-02b-dramatic-opportunity.md
git commit -m "docs(demo): add underwriting recording guides (clips 01, 02, 02b)"
```

---

### Task 3: 사후 감시·추심 및 동의 만료 클립 가이드 3종 작성 (`clip-03`, `clip-04`, `clip-05`)

**Files:**
- Create: `docs/demo/recording/clip-03-postloan-collections-approval.md`
- Create: `docs/demo/recording/clip-04-agent-auto-send.md`
- Create: `docs/demo/recording/clip-05-consent-expiry-deletion.md`
- Modify: `docs/demo/recording/README.md` (`## 전체 클립 맵` 표에 나머지 3개 행 추가)
- Modify: `docs/demo/recording/clip-01-live-apply-opportunity.md` (후속 연계 메모에 `clip-05-consent-expiry-deletion.md` 링크 연결)

**Interfaces:**
- Consumes: `docs/demo/recording/README.md`, `docs/demo/fallback.md` (`L1`, `A1`, `P`), `src/console/templates/loan.html`, `borrower_plans.html`, `_consents.html`, `proof.html`
- Produces:
  - `docs/demo/recording/clip-03-postloan-collections-approval.md`
  - `docs/demo/recording/clip-04-agent-auto-send.md`
  - `docs/demo/recording/clip-05-consent-expiry-deletion.md`

- [ ] **Step 1: `clip-03-postloan-collections-approval.md` 작성**

표준 7개 `##` 섹션 템플릿으로 작성하고 아래 확정 사항을 모두 반영한다:
- **셀러·규칙:** `seller-dailylook-01` (Seongsu Daily Look, `L1` 새로 생성). `tests/mockapis/test_usd_scenes.py` 기준 사후 경보 사다리 **4주차 `watch` → 5주차 `medium` → 7주차 `high`**.
- **섹션 2(사전 조건 체크리스트 — 카메라 켜기 전 완료):**
  - `/apply?applicant_id=seller-dailylook-01`에서 필수 체크박스 3개(`input.consent`)만 켜고(**`#auto-adjust-consent input[name="auto_adjust"]` 체크박스 절대 끄기** — 켜면 9주차 고객 응답 멈춤이 발동하지 않음), `5000`·`6`으로 `Apply` → 심사 대기 후 `/applications/<새 ID>`에서 `Approve` (`5000`) → `Approved` 전환 및 `Post-loan monitoring` 버튼 확인.
  - 전후 `ops eval`·`ops gateway probe` 중단 확인, 가급적 `08:00\~21:00(KST)` 내 수행.
- **섹션 3(녹화 시작 상태):** `/loans/<새 ID>` (26주 재생 시작 전, `Replay 26 post-loan weeks` 버튼 활성 상태).
- **섹션 4(단계별 녹화 절차):**
  1. `Replay 26 post-loan weeks` 버튼 클릭.
  2. **`[편집 컷/배속 구간]`** 주간 진행 대기 중 **4주차 `watch`**, **5주차 `medium`**, **7주차 `high`** 경보 상승과 `Agent watch journal`·주간 그래프를 포착(각 경보 단계가 보이는 프레임 2\~3초 유지).
  3. **9주차 고객 안내 멈춤 및 셀프 상환 플랜 응답 (최종 영상에 유지):** `section.resume-card`에 `Awaiting customer response` / `Replay paused after processing week N. Pending items:` 표시 확인(2\~3초) → 고객 콘솔 `/borrower/seller-dailylook-01/plans` 이동 → `Repayment plan offer` 표와 옵션을 비춘 뒤 `Choose: Keep current schedule` 클릭 → `Your current schedule stays in place.` 확인(2초) → `/loans/<새 ID>`로 복귀 → `Continue replay` 클릭.
  4. **`[편집 컷]`** 재생 재개 후 3회차 미납 발생·멈춤(약 13주차)까지 대기 구간 컷.
  5. `Collections proposal` 카드(`Awaiting officer approval`) 포커스: `Why officer approval: Hardship signal: …`, `Basis`, `Policy check results`, `Message to send to the customer`를 순서대로 3초씩 비춤.
  6. `Collections proposal decision`에서 `Approve (send the proposed message as is)` 선택(`include_hardship` 체크박스는 **체크하지 않음**) → `Send decision` 클릭 → `Delivery result` 확인(`08:00\~21:00 KST` 밖이면 `Deferred` 정상 안내).
- **주의·대체:** `Why officer approval`에 `Fallback draft`가 뜨면 결정하지 말고 APIM 부하를 피해 `L1` 새로 생성. 이 대출에서는 절대 `Expire now (demo)` 실행 금지.

- [ ] **Step 2: `clip-04-agent-auto-send.md` 작성**

표준 7개 `##` 섹션 템플릿으로 작성하고 아래 확정 사항을 모두 반영한다:
- **셀러·규칙:** `seller-petcare-16` (Bundang Pet Care Shop, `A1` 기존 건 `app-20261203-3af8e2` 그대로 사용 — 조회 전용, 반복 촬영 가능). `src/mockapis/postloan.py` `missed_debit` 시나리오(자동이체 동의 만료로 1회차만 미납, 5영업일 뒤 재출금, 위험 신호 없음).
- **녹화 절차 핵심:**
  1. 시작 URL: `/loans/app-20261203-3af8e2` (`Loan repaid`, 26주 재생 완료 상태).
  2. 상단 KPI 줄에서 `Alerts`가 `0`인 점 확인(2\~3초).
  3. `Repayment ledger`에서 1회차 행(`Collections case` 열림, `Outstanding balance` `$0`)과 표 상단 안내문("The agent sends a pre-approved reminder on its own only for a first missed installment without hardship signals.")을 3초 비춤.
  4. `Collections proposal` 카드로 스크롤해 `Sent by agent (auto, pre-approved script)` 배지, 모두 ✔인 `Policy check results`, `Delivery result: Sent`, 보낸 문구, 그리고 **심사역 결정 폼이 없음**을 3\~4초 비춤.
- **주의·대체:** 절대 `Expire now (demo)` 실행 금지. 혹시 새로 생성해야 할 경우 반드시 `08:00\~21:00 KST`에 `seller-petcare-16` 신청·승인·26주 재생(`../fallback.md` 참조).

- [ ] **Step 3: `clip-05-consent-expiry-deletion.md` 작성**

표준 7개 `##` 섹션 템플릿으로 작성하고 아래 확정 사항을 모두 반영한다:
- **대상·규칙:** Clip 01에서 만든 `seller-snackbox-22` 라이브 건 또는 별도 버리는 신청 건(`seller-bakery-20` 권장) + 사전 삭제 증명 **P** (`app-20261203-1ff177`, `/consents/4180fe4c2cb54a95817681ec38072a2d/proof`). [ADR-009](../../adr/ADR-009-deletion-vs-explainability.md).
- **필수 안전 경고(섹션 2·6 양쪽 명시):**
  - **`L1`·`A1` 대출 건에서는 `Expire now (demo)`를 절대 실행하지 않는다** (원천 데이터 삭제로 사후 재생 불가).
  - **고객 콘솔 `Consent management` 메뉴의 동의 철회는 사용하지 않는다** (신청이 `Closed (revoked)`로 종료됨).
- **녹화 절차 핵심:**
  1. 시작 URL: `/applications/<대상 ID>`의 `#tab-consent-tab` (`Consent & data`) 탭.
  2. `Consent` 표에서 상태 `Active` 행의 `Expire now (demo)` 버튼 클릭 → 접수 화면 확인(2초).
  3. **`[편집 컷]`** 만료 처리 후 삭제 증명 완료까지 약 13초 대기(2026-12-03 실측) → 대상 상세 `Consent & data` 탭 새로고침해 `Deletion proof` 링크(`a[href^="/consents/"]`) 생성 확인 후 클릭(지연·`Incomplete` 시 사전 증명 `P` 주소로 대체).
  4. `/consents/<ID>/proof` 화면에서 `Deletion proof <ID>` **Complete** 배지, `Deleted items` 표(항목별 `Verified`), `Source data inventory before deletion`의 `sha256` 해시 목록, `Retained items`(파생 지표·근거 ID)을 순서대로 3초씩 비춤.

- [ ] **Step 4: `README.md` 클립 맵 완성 및 `clip-01` 후속 링크 연결 후 테스트 실행**

`docs/demo/recording/README.md`의 `## 전체 클립 맵` 표에 `clip-03`, `clip-04`, `clip-05` 3개 행을 추가(총 6개 행 완성)하고, `clip-01-live-apply-opportunity.md`의 섹션 6에 `[Clip 05](clip-05-consent-expiry-deletion.md)` 링크를 연결한다.

Run: `pytest tests/docs/test_docs.py -v`
Expected: PASS

- [ ] **Step 5: 커밋**

```bash
git add docs/demo/recording/README.md docs/demo/recording/clip-01-live-apply-opportunity.md docs/demo/recording/clip-03-postloan-collections-approval.md docs/demo/recording/clip-04-agent-auto-send.md docs/demo/recording/clip-05-consent-expiry-deletion.md
git commit -m "docs(demo): add post-loan, auto-send, and consent deletion recording guides"
```

---

### Task 4: 리뷰 포커스 회귀 테스트 완성 및 전체 문서 품질 검증

**Files:**
- Modify: `tests/docs/test_docs.py` (Review Focus 5개 실패 모드를 핀하는 테스트 추가)

**Interfaces:**
- Consumes: `docs/demo/recording/README.md` 및 6개 `clip-*.md` 파일 전체
- Produces: `tests/docs/test_docs.py`의 녹화 가이드 구조·안전 경고·GFM 물결표 회귀 테스트 4건

- [ ] **Step 1: Review Focus 테스트 작성**

`tests/docs/test_docs.py`에 아래 4개 테스트 함수를 추가한다:

```python
RECORDING_CLIPS = (
    "clip-01-live-apply-opportunity.md",
    "clip-02-hidden-risk.md",
    "clip-02b-dramatic-opportunity.md",
    "clip-03-postloan-collections-approval.md",
    "clip-04-agent-auto-send.md",
    "clip-05-consent-expiry-deletion.md",
)
RECORDING_CLIP_SECTIONS = (
    "## 1. 클립 개요",
    "## 2. 사전 조건 체크리스트",
    "## 3. 녹화 시작 상태",
    "## 4. 단계별 녹화 절차",
    "## 5. 화면 검증 체크포인트",
    "## 6. 녹화 후 정리 및 주의사항",
    "## 7. 막힐 때 대체 경로",
)


def test_recording_required_clips_exist():
    rec_dir = ROOT / "docs" / "demo" / "recording"
    missing = [name for name in RECORDING_CLIPS if not (rec_dir / name).is_file()]
    assert missing == []


@pytest.mark.parametrize("name", RECORDING_CLIPS)
def test_recording_clip_has_required_sections(name):
    text = (ROOT / "docs" / "demo" / "recording" / name).read_text(encoding="utf-8")
    assert [sec for sec in RECORDING_CLIP_SECTIONS if sec not in text] == []


def test_recording_safety_warnings_present():
    rec_dir = ROOT / "docs" / "demo" / "recording"
    for name in ("README.md", "clip-01-live-apply-opportunity.md", "clip-02b-dramatic-opportunity.md", "clip-03-postloan-collections-approval.md"):
        assert "auto_adjust" in (rec_dir / name).read_text(encoding="utf-8"), name
    clip05 = (rec_dir / "clip-05-consent-expiry-deletion.md").read_text(encoding="utf-8")
    assert "L1" in clip05 and "A1" in clip05
    assert "Consent management" in clip05


@pytest.mark.parametrize("doc", sorted((ROOT / "docs" / "demo" / "recording").glob("*.md")), ids=_id)
def test_recording_docs_escape_range_tildes(doc):
    # 코드 블록·인라인 코드 밖의 같은 문단에 비이스케이프 ~ 가 2개 이상이면 GFM 취소선으로 깨진다.
    text = re.sub(r"`[^`]+`", "", _text(doc))
    bad = [
        para.splitlines()[0][:60]
        for para in re.split(r"\n\s*\n", text)
        if len(re.findall(r"(?<!\\)~", para)) >= 2
    ]
    assert bad == []
```

- [ ] **Step 2: 전체 문서 테스트 실행**

Run: `pytest tests/docs/test_docs.py -v`
Expected: PASS (모든 신규·기존 문서 허브 테스트 100% 통과; 실패하는 GFM 물결표나 누락 섹션이 발견되면 즉시 해당 문서 수정 후 재실행)

- [ ] **Step 3: 최종 변경 diff 점검**

Run: `git status -s && git diff --stat`
Expected: 변경 파일이 계획의 File Structure(`tests/docs/test_docs.py`, `docs/demo/demo-script.md`, `docs/demo/recording/README.md`, 6개 `clip-*.md`)와 정확히 일치하고, `README.md`·`src/`·`infra/`는 건드리지 않음.

- [ ] **Step 4: 커밋**

```bash
git add tests/docs/test_docs.py
git commit -m "test(docs): verify modular demo recording guides structure and safety rules"
```
