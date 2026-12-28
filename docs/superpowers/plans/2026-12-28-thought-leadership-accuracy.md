# 기고문·백서 사실 정합(F 묶음) 실행 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 백서 한·영과 기술 기고문 3편의 사실 오류·재현 불가 숫자·깨지는 그림·빠진 근거를 바로잡아, 심사자가 근거를 따라가도 어긋나는 곳이 없게 한다.

**Architecture:** 토큰 수치는 커밋된 부하 문서(`docs.json`)에서 다시 계산하는 순수 함수 + CLI(`src/opsmetrics/rewrite_tokens.py`)와 보고서로 뒷받침한다. Mermaid는 백서 게시 단계가 front matter에 `mermaid: true`를 달고, 블로그 기본 레이아웃이 그 페이지에서만 버전 고정 CDN 스크립트로 그린다. 나머지는 문서 수정이다.

**Tech Stack:** Python 3(pytest), Jekyll(minima + kramdown, GitHub Pages), Mermaid 13.0.0 ESM(jsDelivr), Markdown

**Spec:** `docs/superpowers/specs/2026-12-28-thought-leadership-accuracy-design.md`

## Global Constraints

- 장표(`docs/deck`), Q&A 은행, 데모 문서는 고치지 않는다.
- 사람 검토 점수, 이해관계자 발언, 외부 게시 URL을 지어내지 않는다.
- 재계산 값이 기존 숫자와 다르면 정의를 바꾸지 않고 기고문을 고친다.
- 문체: 백서는 평서체, 기고문은 합쇼체. 한·영 두 판을 같이 고친다(영문 자동 확장 기고문은 별도 원고라 수치 문단이 없다).
- Markdown 표 안 `|`는 `\|`, 범위 물결은 코드 밖에서 `\~`로 쓴다.
- 조기경보 경로 식을 담은 줄은 `stable은 0일만` / `stable only at day 0`을 그대로 포함해야 한다(`tests/docs/test_docs.py:292-299`).
- Mermaid 버전은 `13.0.0`으로 고정: `https://cdn.jsdelivr.net/npm/mermaid@13.0.0/dist/mermaid.esm.min.mjs`(2026-12-28 200 확인).
- 커밋은 `git -c core.autocrlf=false commit`, trailer `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>` · `Copilot-Session: 05f1ca1b-6073-417d-bfb1-6b546f82cb58`.
- 리포 루트의 관련 없는 미추적 파일(ama-origin.md, ama-rubric-01.md, capstone-pitch-*.pptx 등)은 커밋하지 않는다.

## Review Focus

1. `assess` 단계가 없거나 `usage`가 `null`인 신청 → 분모(신청 수)에는 들어가고 토큰은 0으로 센다. Task 1 테스트로 고정.
2. 분석가가 아닌 모델(`gpt-5.6-luna` 검토자) 항목이 초안·재작성 순서에 끼어든 경우 → 무시하고 분석가 항목 순서만 본다. Task 1 테스트로 고정.
3. `runs`에 런이 0개나 2개 이상인 `docs.json` → 어느 런을 셀지 모호하므로 `ValueError`. Task 1 테스트로 고정.
4. Mermaid 블록이 없는 백서 → `mermaid` 키 없음(스크립트 안 불림). Task 2 테스트로 고정.
5. 공개 페이지의 kramdown 실제 출력(`div.language-mermaid > … > code`)에서 그림이 그려지는지 → Task 2 Step 6 브라우저 확인과 병합 뒤 공개 페이지 확인.

---

### Task 1: 분석가 토큰 재현 집계와 보고서(#33)

**Files:**
- Create: `src/opsmetrics/rewrite_tokens.py`
- Create: `tests/opsmetrics/test_rewrite_tokens.py`
- Create: `ops/reports/token-rewrite-20261219/report.md`
- Modify: `docs/token-aware-autoscaling.md:92-100`, `docs/token-aware-autoscaling.en.md`(제목 바로 아래)

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class TokenSplit: applications: int; draft: int; rewrite: int; retry: int; multi_round: int; retried: int`, 메서드 `per_application() -> dict[str, float]`(키 `draft`·`rewrite`·`retry`·`total`, 각 합 ÷ `applications`)
  - `split_analyst_tokens(docs: list[dict], model: str = "gpt-5.6-sol") -> TokenSplit`
  - `load_run(path: Path) -> tuple[str, list[dict]]`: `{"runs": {run_id: docs}}`에서 유일한 런을 돌려준다. 런 수가 1이 아니면 `ValueError`.
  - CLI `python -m opsmetrics.rewrite_tokens <docs.json>...` → `{run_id: {"applications":…, "draft":…, …, "per_application": {...}}}` JSON 출력(`officer_pilot.py:91-100` 패턴)

정의: 신청마다 `steps` 중 `step == "assess"`인 항목을 순서대로 본다. 토큰 = `input_tokens + output_tokens`. 첫 assess 단계의 분석가 항목 중 첫째 = 초안, 나머지 = 재작성. 둘째 이후 assess 단계의 분석가 항목 = 재시도. `multi_round` = 첫 assess 단계에 분석가 항목이 2개 이상인 신청 수, `retried` = assess 단계가 2개 이상인 신청 수.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
from pathlib import Path
import pytest
from opsmetrics.rewrite_tokens import TokenSplit, load_run, split_analyst_tokens

ROOT = Path(__file__).resolve().parents[2]

def _u(model, i, o): return {"model": model, "input_tokens": i, "output_tokens": o, "calls": 1}

def test_split_separates_draft_rewrite_retry_and_ignores_reviewer():
    docs = [
        {"steps": [{"step": "assess", "usage": [_u("gpt-5.6-luna", 999, 1), _u("gpt-5.6-sol", 10, 5),
                                                _u("gpt-5.6-luna", 999, 1), _u("gpt-5.6-sol", 7, 3)]},
                   {"step": "assess", "usage": [_u("gpt-5.6-sol", 4, 1)]}]},
        {"steps": [{"step": "collect", "usage": None}]},
        {"steps": [{"step": "assess", "usage": None}]},
    ]
    s = split_analyst_tokens(docs)
    assert s == TokenSplit(applications=3, draft=15, rewrite=10, retry=5, multi_round=1, retried=1)
    assert s.per_application() == {"draft": 5.0, "rewrite": 10 / 3, "retry": 5 / 3, "total": 10.0}

@pytest.mark.parametrize("runs", [{}, {"a": [], "b": []}])
def test_load_run_rejects_ambiguous_files(tmp_path, runs):
    p = tmp_path / "docs.json"; p.write_text(__import__("json").dumps({"runs": runs}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_run(p)

@pytest.mark.parametrize("run, expected, multi, retried", [
    ("20261219003724", {"draft": 29_610, "rewrite": 32_228, "retry": 5_682, "total": 67_520}, 22, 5),
    ("20261219022222", {"draft": 31_744, "rewrite": 14_928, "retry": 0, "total": 46_672}, 15, 0),
])
def test_committed_load_runs_reproduce_article_figures(run, expected, multi, retried):
    run_id, docs = load_run(ROOT / "ops" / "reports" / f"load-{run}" / "docs.json")
    s = split_analyst_tokens(docs)
    assert run_id == f"load-{run}" and s.applications == 48
    assert {k: round(v) for k, v in s.per_application().items()} == expected
    assert (s.multi_round, s.retried) == (multi, retried)
```

- [ ] **Step 2: 실패 확인**

Run: `.\.venv\Scripts\python.exe -m pytest tests/opsmetrics/test_rewrite_tokens.py -q -p no:cacheprovider`
Expected: FAIL(`ModuleNotFoundError: opsmetrics.rewrite_tokens`)

- [ ] **Step 3: `src/opsmetrics/rewrite_tokens.py` 구현**

위 Interfaces와 정의대로. 모듈 docstring은 정의 한 문단(argparse description으로 재사용). `load_run`은 `utf-8`로 읽는다.

- [ ] **Step 4: 통과 확인**

Run: `.\.venv\Scripts\python.exe -m pytest tests/opsmetrics -q -p no:cacheprovider`
Expected: 전부 PASS

- [ ] **Step 5: 보고서 작성**

`.\.venv\Scripts\python.exe -m opsmetrics.rewrite_tokens ops/reports/load-20261219003724/docs.json ops/reports/load-20261219022222/docs.json` 출력으로 `ops/reports/token-rewrite-20261219/report.md`를 쓴다(한국어). 담을 것: 재현 명령, 정의, 두 런 표(건당 초안·재작성·재시도·합계, `multi_round`·`retried`), 기고문 대응(첫 시험 "초안 29,610 + 재작성 32,228 = 61,838"은 재시도 단계 건당 5,682를 뺀 값, 두 번째 시험 46,672는 런 전체 합계), 원천이 커밋된 `docs.json`이라 App Insights 보존 기한과 무관하다는 한 줄, 원천 링크.

- [ ] **Step 6: 기고문 연결**

- 한국어판 92\~100행 부근 계산 문단 끝에 `([계산 재현 보고서](../ops/reports/token-rewrite-20261219/report.md))`를 붙이고, 61,838이 재시도 단계를 뺀 값임을 한 구절로 밝힌다.
- 영문판 제목 바로 아래 인용 블록: 한국어판과 제목·구성이 다른 별도 원고이고, 한국어판의 건당 토큰 수치는 같은 보고서에서 재현된다는 두 문장 + 한국어판·보고서 링크.

- [ ] **Step 7: 문서 테스트 후 커밋**

Run: `.\.venv\Scripts\python.exe -m pytest tests/docs tests/opsmetrics -q -p no:cacheprovider` → PASS

```powershell
git add src/opsmetrics/rewrite_tokens.py tests/opsmetrics/test_rewrite_tokens.py ops/reports/token-rewrite-20261219/report.md docs/token-aware-autoscaling.md docs/token-aware-autoscaling.en.md
git -c core.autocrlf=false commit -m "feat(opsmetrics): reproduce rewrite token figures from load docs"
```

---

### Task 2: 공개 백서의 Mermaid 렌더링(#32)

**Files:**
- Modify: `blog/tools/stage_whitepaper.py:36-45`(`_page`)
- Modify: `blog/_layouts/default.html`(`</body>` 앞)
- Test: `blog/tools/tests/test_stage_whitepaper.py:27-39`

**Interfaces:**
- Consumes: 없음
- Produces: 게시된 백서 front matter의 `mermaid: true`(본문에 ```` ```mermaid ````가 있을 때만)

- [ ] **Step 1: 테스트 수정·추가**

- 기존 `test_stage_writes_both_pages_with_front_matter_and_raw_body`의 front matter 단언은 그대로 둔다(KO 픽스처에 Mermaid 없음 → 키 없음).
- 새 테스트 `test_stage_marks_pages_with_mermaid_blocks`: KO 원본에 ```` ```mermaid\nflowchart LR\n  A --> B\n``` ````를 넣고 `stage` 후 ko front matter에 `"mermaid": True`, en(블록 없음)에는 `"mermaid"` 키가 없음을 단언.

- [ ] **Step 2: 실패 확인**

Run: `.\.venv\Scripts\python.exe -m pytest blog/tools/tests/test_stage_whitepaper.py -q -p no:cacheprovider`
Expected: 새 테스트만 FAIL

- [ ] **Step 3: `_page`에서 본문에 `` ```mermaid ``가 있으면 front matter에 `mermaid: true` 한 줄 추가**

- [ ] **Step 4: `default.html`에 조건부 스크립트 추가**

kramdown/rouge는 Mermaid 블록을 `div.language-mermaid` 안 `code`로 내보내므로, 그 텍스트로 `pre.mermaid`를 만들어 바꾼 뒤 그린다. 다크 테마.

```html
{% if page.mermaid %}
<script type="module">
  import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@13.0.0/dist/mermaid.esm.min.mjs";
  for (const code of document.querySelectorAll("div.language-mermaid code, pre > code.language-mermaid")) {
    const box = code.closest("div.language-mermaid") ?? code.parentElement;
    const pre = document.createElement("pre");
    pre.className = "mermaid";
    pre.textContent = code.textContent;
    box.replaceWith(pre);
  }
  mermaid.initialize({ startOnLoad: false, theme: "dark" });
  await mermaid.run({ querySelector: "pre.mermaid" });
</script>
{% endif %}
```

- [ ] **Step 5: 블로그 도구 전체 확인**

Run: `.\.venv\Scripts\python.exe -m pytest blog/tools/tests -q -p no:cacheprovider` → PASS
Run: `.\.venv\Scripts\python.exe -m blog.tools.stage_whitepaper docs blog; .\.venv\Scripts\python.exe -m blog.tools.scan_sensitive blog; .\.venv\Scripts\python.exe -m blog.tools.check_site blog` → 각각 종료 코드 0. 확인 뒤 스테이징 산출물(`blog/ko/white-paper.md`·`blog/en/white-paper.md`)이 원래 추적 대상이 아니면 지운다(`git status`로 확인).

- [ ] **Step 6: 실제 kramdown 출력으로 브라우저 확인**

현재 공개 페이지 `https://freeman9844.github.io/ms-ama-04/ko/white-paper/` HTML을 내려받아 `</body>` 앞에 Step 4 스크립트(리퀴드 태그 제외)를 넣은 임시 파일을 세션 폴더에 만들고, Playwright(Chromium)로 열어 `pre.mermaid svg`가 1개 이상인지 확인한다. 임시 파일은 끝나면 지운다.
Expected: svg 1개 이상, 콘솔 오류 없음

- [ ] **Step 7: 커밋**

```powershell
git add blog/tools/stage_whitepaper.py blog/tools/tests/test_stage_whitepaper.py blog/_layouts/default.html
git -c core.autocrlf=false commit -m "fix(blog): render Mermaid diagrams on the published white paper"
```

---

### Task 3: 백서 한·영 사실·계산식·정직 표기(#30·#31·#35)

**Files:**
- Modify: `docs/thought-leadership.md`, `docs/thought-leadership.en.md`

**Interfaces:** 없음(문서)

- [ ] **Step 1: 30-1 영문 규칙 저장소 문단(EN 103행)**

"Readers … reject a hash mismatch, keep the last good copy, and flag `rules_stale`."를 한국어판 103행과 같은 뜻으로: 해시 불일치는 변조 신호라 정상본으로 돌아가지 않고 즉시 거부하고 경보를 울린다. 통신 장애 때만 마지막 정상본을 15분까지 쓰고 `rules_stale` 표시. 한 번도 못 읽었거나 15분을 넘겼거나 해시가 다르면 503 `rules_unavailable`. 판정 기록의 `rules_sha256` 문장도 한국어판처럼 넣는다. 근거 `docs/adr/ADR-003-deterministic-policy.md:67-68`.

- [ ] **Step 2: 30-2 4장 저자 노트(한 130행·영 130행)**

마지막 문장을 현행으로: 저위험 첫 미납(다른 위험 신호 없음, 사전 승인 문구, 검사 통과)의 안내는 코드가 자동 발송하고, 그 밖의 추심 제안은 건마다 심사역 승인을 받는다([ADR-013](adr/ADR-013-agent-autonomy-mapping.md)). 같은 장 본문의 자동 발송 조건 표현과 맞춘다.

- [ ] **Step 3: 30-3 확장 사례 문단(한 216행·영 215행)**

"재시도를 다 쓴 2건이 `analyst_unavailable`로 끝났다" → 평가 시도 2회가 재시도를 소진해 `analyst_unavailable`로 끝났고, 단계 재시도로 48건 모두 심사역 대기에 도달했다(`ops/reports/load-20261219003724/report.md`의 도달 48/48, 시도 결과 통과 48·`review_not_passed` 3·`analyst_unavailable` 2). 영문판도 같은 뜻.

- [ ] **Step 4: 31-1 10장 체크리스트(한 264행·영 263행)**

"자동 확장 상한(복제본 × 동시 처리)이 … TPM 안에" → "최대 동시 실행 수(복제본 × 복제본당 동시 처리) × 실행당 분당 토큰이 가장 좁은 하류 한도(게이트웨이 TPM 등) 안에". 영문은 "max concurrent runs (replicas × per-replica concurrency) × tokens per minute per run".

- [ ] **Step 5: 31-2 9장 조기경보 행(한 236행·영 235행)**

경로 식을 `셀러 12명 × (충격 시나리오 8개 × 충격 시점 0·28·56일 + stable은 0일만 1개) × 시드 3개 = 900경로`로. 영문 `12 usd-v2 sellers × (8 shock scenarios × onset 0/28/56 days + stable only at day 0) × 3 seeds = 900 paths`. 식 줄은 Global Constraints의 문구를 유지.

- [ ] **Step 6: 31-3 macro F1 옛 정의 표시(한 202·237행, 영 201·236행)**

`macro F1 0.778→0.920` 바로 뒤에 `(옛 정의, [근거 색인](evidence.md#실측-보고서-색인) 참고)` / `(old definition; see the [evidence index](evidence.md#실측-보고서-색인))`.

- [ ] **Step 7: 35 정직 표기**

- 11장 "사람 검토 미기입"(한 279행, 영 대응 줄) → "사람 검토 미실시": 표본 표가 비어 있는 것은 사람 검토를 아직 하지 않았기 때문이라고 명시.
- 2장 후원자 문장(한·영 34행) 뒤에 한 문장: CBO·CRO·심사역의 요구는 과제 사례에서 옮긴 역할 관점 가정이며, 실제 이해관계자 인터뷰나 피드백은 받지 않았다.

- [ ] **Step 8: 확인과 커밋**

Run: `.\.venv\Scripts\python.exe -m pytest tests/docs -q -p no:cacheprovider` → PASS
Run: `git --no-pager diff --stat` → 백서 두 파일만

```powershell
git add docs/thought-leadership.md docs/thought-leadership.en.md
git -c core.autocrlf=false commit -m "docs(white-paper): align facts, formulas and honesty notes with sources"
```

---

### Task 4: API 추적·Foundry 삭제 기고문 누락 보완(#34)

**Files:**
- Modify: `docs/ai-gateway-api-trace.md:112`, `docs/ai-gateway-api-trace.en.md:110`
- Modify: `docs/foundry-deletion.md`, `docs/foundry-deletion.en.md`

**Interfaces:** 없음(문서)

- [ ] **Step 1: 34-1 `gpt-6-luna` 탈락 사유**

선정 문단 끝에 두 번째 관문을 한 문장으로: 반사실 일관성을 재지 못해(`needs_counterfactual`, full 자리 확인 회차 필요) 그 기준으로도 교체할 수 없었다. 링크 `[비교 보고서](../eval/reports/compare-20261217T034807Z/compare.md)`(영문 `[comparison report]`). 원문 근거는 `compare.md:12`.

- [ ] **Step 2: 34-2 Foundry 삭제 근거 링크**

펜스 배포·라이브 대조를 말하는 문단(또는 맺음 앞)에 한 문장: 실제 배포와 대조 기록은 [운영 실행 기록](runbook/deploy-history.md#2026-12-10-동의-펜스-대조pr-105-106)의 2026-12-10\~11 동의 펜스 절(PR #105\~#109, `deploy-history.md:1558-1596`)에 있다. 앵커는 첫 절 제목 `## 2026-12-10 동의 펜스 대조(PR #105, #106)`에서 나온 것이므로 `tests/docs`의 앵커 테스트로 확인한다.

- [ ] **Step 3: 확인과 커밋**

Run: `.\.venv\Scripts\python.exe -m pytest tests/docs -q -p no:cacheprovider` → PASS(새 링크·앵커 해석 포함)

```powershell
git add docs/ai-gateway-api-trace.md docs/ai-gateway-api-trace.en.md docs/foundry-deletion.md docs/foundry-deletion.en.md
git -c core.autocrlf=false commit -m "docs(articles): add missing selection gate and deletion evidence links"
```

---

### Task 5: 심사자 경로와 근거 색인(#35·#36)

**Files:**
- Modify: `README.md:60-69`
- Modify: `docs/evidence.md:18,19,21,22,28-30,70`, 조기경보 백테스트 행(같은 파일 "USD 조기경보 리드 백테스트" 행)

**Interfaces:**
- Consumes: Task 1 보고서 경로 `ops/reports/token-rewrite-20261219/report.md`

- [ ] **Step 1: README 심사자 읽는 순서**

6번 뒤에 7번: "D 제출본(사고 리더십): 공개 백서 [한](https://freeman9844.github.io/ms-ama-04/ko/white-paper/)·[영](https://freeman9844.github.io/ms-ama-04/en/white-paper/)과 기술 기고문 3편([자동 확장](docs/token-aware-autoscaling.md)·[API 추적](docs/ai-gateway-api-trace.md)·[Foundry 삭제](docs/foundry-deletion.md), 각 영문판 포함)".

- [ ] **Step 2: evidence B행 피치 장표 수치**

- B1(18행)·B2(19행): "본편 42장·부록 22장(64장)" → "본편 47장·부록 22장(69장)", "본편 42장 vs 부록 22장" → "본편 47장 vs 부록 22장".
- B5(22행): "본편 예상 약 52분 56초(말 + 영상, 목표 53분)" → "본편 예상 59분 57초(말 51분 52초 + 영상 8분 05초, 목표 60분), 영문판 57분 44초". 근거 `docs/deck/capstone-pitch.script.md:3`.
- B6(23행): "64장 피치 장표" → "69장 피치 장표(한·영)".

- [ ] **Step 3: evidence D행**

- D1·D2: 증거 칸에 기고문 3편(한·영)과 토큰 재현 보고서 `ops/reports/token-rewrite-20261219/report.md`를 더한다.
- D3: 대표 제출본으로 백서 공개 URL 한·영을 명시. 기고문 3편은 Pages에 게시하지 않고 리포에 있다는 점, 외부 채널 게시 URL은 아직 없다는 기존 문장은 유지.

- [ ] **Step 4: 사람 검토와 조기경보 식**

- 70행 인용 블록 제목 "사람 검토 미기입" → "사람 검토 미실시", 본문에 아직 사람 검토를 하지 않았다고 명시. 링크 앵커는 그대로.
- 조기경보 리드 백테스트 행의 식을 Task 3 Step 5와 같은 형태로(`stable은 0일만` 유지).

- [ ] **Step 5: 확인과 커밋**

Run: `.\.venv\Scripts\python.exe -m pytest tests/docs -q -p no:cacheprovider` → PASS

```powershell
git add README.md docs/evidence.md
git -c core.autocrlf=false commit -m "docs(evidence): route reviewers to D submissions and refresh deck figures"
```

---

### Task 6: PR·배포 확인

**Files:** 없음

- [ ] **Step 1: 브랜치와 spec·plan 커밋**

작업 시작 시 `git switch -c docs/f-thought-leadership-accuracy`로 만들고, spec·plan을 첫 커밋으로 넣는다(`docs/superpowers/specs/2026-12-28-thought-leadership-accuracy-design.md`, 이 파일).

- [ ] **Step 2: 전체 확인**

Run: `.\.venv\Scripts\python.exe -m pytest tests/docs tests/opsmetrics blog/tools/tests -q -p no:cacheprovider` → PASS

- [ ] **Step 3: push·PR**

```powershell
$env:GH_TOKEN = gh auth token -u freeman9844
git -c credential.helper= -c "credential.helper=!gh auth git-credential" push -u origin docs/f-thought-leadership-accuracy
gh pr create -R freeman9844/ms-ama-04 --base main --title "docs: align thought-leadership submissions with sources (F)" --body-file <세션 폴더의 본문 파일>
gh pr checks <N> -R freeman9844/ms-ama-04 --watch --interval 30
```

Expected: CI·Blog Pages 빌드 모두 통과

- [ ] **Step 4: 병합과 공개 페이지 확인**

`gh pr merge <N> -R freeman9844/ms-ama-04 --squash --delete-branch` 뒤 Pages 배포 완료를 기다려 `https://freeman9844.github.io/ms-ama-04/ko/white-paper/`·`/en/white-paper/`를 Playwright로 열고 `pre.mermaid svg` 존재를 확인한다. 로컬 `main`을 당기고 브랜치를 지운다.
