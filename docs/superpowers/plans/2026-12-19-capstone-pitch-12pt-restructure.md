# AMALend 피치 장표 — 본문 12pt와 본편 재구성 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 피치 장표의 내용 글씨를 모두 12pt 이상으로 올리고, 본편을 35장(원래 3장, 설계 원칙, 운영 관측, 기술 차별점 포함)으로 재구성한다.

**Architecture:** 생성기(`docs/deck/tools/pitchdeck/`)의 글자 하한과 기본 크기를 12pt로 올린다. 렌더 뒤에는 틀 밖 글자 크기를 검사해 빌드에서 강제한다. 내용 원본 YAML은 장 순서를 바꾸고 새 장을 쓴 뒤, 12pt에서 넘치는 장의 문장을 줄인다. 장 번호 참조는 테스트에 장 id로 고정해, 순서가 바뀌면 바로 드러나게 한다.

**Tech Stack:** Python 3, python-pptx, PyYAML, pytest, ruff, PowerPoint 렌더(`msdeck-msdeck_render`)

**Spec:** `docs/superpowers/specs/2026-12-19-capstone-pitch-12pt-restructure-design.md`

## Global Constraints

- 내용 글씨 하한: `MIN_PT = 12.0`, 기본 크기 `BODY_PT = 12.0`
- 틀 예외(검사 제외)는 다음 두 띠뿐이다. 둘 다 위치(px)로 판별한다.
  - 위쪽 라벨·쪽 번호 줄: top < 50
  - 하단 출처 줄: top ≥ 682
- 12pt보다 큰 글씨(제목 24, 요지 12, 상자 제목 12, 타일 값 14 등)는 크기를 그대로 둔다.
- 1219 스타일 토큰(색, 여백, 제목 크기)은 바꾸지 않는다.
- 본편 35장, 부록 19장(구분 장 포함), 모두 54장
- 본편 발표 시간은 47\~49분이다. 막별 목표(각 ±1분)는 다음과 같다.

  | 막 | 1 | 2 | 3 | 4 | 5 |
  |---|---|---|---|---|---|
  | 목표 | 8분 | 7분 | 14분 | 11분 | 8분 |

- "합성"이라는 말
  - 화면: poc에만 쓴다.
  - 노트 본문: cover와 poc에만 쓴다.
- 본편 화면과 노트 본문에 실행 ID(`RUN_ID` 패턴)를 쓰지 않는다.
- 본편 화면의 `$`·`%` 수치는 `capstone-1215.pptx` 또는 `capstone.script.md`에 있어야 한다. principles, ops, tech-diff도 이 검사를 받는다.
- 부록 장은 `optional: true`이고 id는 `ap-`로 시작한다. 본편 장은 둘 다 아니다.
- 화면에서 뺀 사실이 노트 본문에 없으면 그 장 노트의 `질의응답 참고:` 줄로 옮긴다. 이 줄은 발표 시간에 들어가지 않는다.
- "현행 N장" 표현은 `capstone-1215.pptx`의 장 번호를 가리킨다. 이번 재구성에서 바꾸지 않는다.
- 문서와 커밋 메시지는 한국어로 쓴다. markdown의 범위 `~`는 `\~`로 이스케이프한다.
- 커밋 trailer
  - `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`
  - `Copilot-Session: 1c1ff04f-5e96-4354-9214-5507c75e1267`
- 명령(PowerShell)
  - 테스트: `python -m pytest tests/docs -q`
  - 린트: `python -m ruff check docs/deck/tools tests/docs`
  - 저장소 빌드: `$env:PYTHONPATH='docs/deck/tools'; python -m pitchdeck docs/deck/capstone-pitch.yaml`

## Review Focus

1. **PowerPoint의 실제 줄바꿈이 추정보다 길어 글자가 상자 밖으로 나가는 경우.** 빌드는 추정만 검사하므로, 발표자는 화면에서 잘린 글을 보게 된다. → Task 5에서 54장을 모두 렌더해 확인한다.
2. **순서를 바꾼 뒤 노트의 다리 문장이 사라진 장을 가리키는 경우.** 예: solution 노트의 "다른 길과 비교해 보겠습니다" → Task 3 `test_no_bridge_to_removed_slide`
3. **지운 why-amalend 장의 사실(22.2%, 84.7%, 문헌 가정 $3,500)이 장표 어디에도 남지 않는 경우.** 질의응답에서 답할 근거가 사라진다. → Task 3 `test_removed_slide_facts_kept`
4. **journey만 고치고 노트나 다른 장에는 "의견 → 판정" 순서가 남는 경우** → Task 3 `test_journey_policy_before_opinion`(steps, 표, 노트)
5. **12pt 검사가 표 셀 글자를 빼먹는 경우.** 표가 가장 많이 넘치는 부품이다. → Task 1 `test_small_runs_reports_table_cells_and_skips_frame`

---

### Task 1: 생성기 12pt 하한과 빌드 강제

**Files:**
- Modify: `docs/deck/tools/pitchdeck/style.py`(`MIN_PT` 줄)
- Modify: `docs/deck/tools/pitchdeck/components.py`
  - `_box`, `TABLE_PT`, `_steps`, `_screen`, `_tiles`
- Create: `docs/deck/tools/pitchdeck/check.py`
- Modify: `docs/deck/tools/pitchdeck/build.py`
  - `_value_band`, `render_cover`, `render_closing`, `build`
- Test: `tests/docs/test_pitchdeck.py`

**Interfaces:**
- Produces
  - `style.MIN_PT = 12.0`, `style.BODY_PT = 12.0`
  - `components.CAPTION_H = 36`
  - `check.small_runs(prs, floor: float) -> list[str]`
    - 틀 밖에서 `floor`보다 작거나 크기가 없는 글자를 찾는다.
    - 반환 항목 형식: `"{장 번호}장 {글 앞 20자} {크기}pt"`
    - 텍스트 상자와 표 셀을 모두 본다.
  - `build()` 동작: 렌더 뒤 `small_runs(prs, S.MIN_PT)`가 비어 있지 않으면 `DeckBuildError("12pt 미만 글자: …")`를 낸다.

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
def test_fit_floor_is_12pt():
    assert 12 <= fit_size(["가" * 40], 400, 60, 14, where="x") < 14
    with pytest.raises(DeckBuildError, match="x"):
        fit_size(["가" * 60], 400, 60, 12, where="x")   # 12pt 3줄 = 76px > 60, 12 아래로 줄이지 않음


def test_small_runs_reports_table_cells_and_skips_frame():
    prs = Presentation(); prs.slide_width, prs.slide_height = px(1280), px(720)
    s = prs.slides.add_slide(prs.slide_layouts[6])
    add_text(s, 48, 24, 300, 20, ["라벨"], 10, color="000000")      # 틀(위)
    add_text(s, 900, 682, 300, 16, ["출처"], 8, color="000000")     # 틀(아래)
    add_text(s, 48, 200, 300, 40, ["본문"], 10, color="000000")
    cell = s.shapes.add_table(1, 1, px(48), px(300), px(200), px(40)).table.cell(0, 0)
    set_font(cell.text_frame.paragraphs[0].add_run(), 11, "000000"); cell.text_frame.paragraphs[0].runs[0].text = "셀"
    assert small_runs(prs, 12) == ["1장 본문 10.0pt", "1장 셀 11.0pt"]


def test_content_text_is_at_least_12pt(tmp_path):
    body = {"left": [{"type": "steps", "items": [{"text": "분류", "role": "ai"}, {"text": "판정", "role": "code"}], "h": 72},
                     {"type": "table", "rows": [["a", "b"], ["1", "2"]]},
                     {"type": "tiles", "items": [{"value": "약 2.9분", "label": "p95"}]}],
            "right": [{"type": "box", "title": "t", "items": ["x"]},
                      {"type": "screen", "file": "console-tab-policy.png", "caption": "정책 탭 · 룰셋 버전과 사유 코드"}]}
    prs = spec(tmp_path, [{**CONTENT, "body": body}, COVER, CLOSING])
    assert small_runs(prs, 12) == []
    cap = next(sh for sh in prs.slides[0].shapes if sh.has_text_frame and sh.text_frame.text.startswith("정책 탭"))
    assert cap.height == 36 * 9525
```

- `test_fit_shrinks_then_fails`는 `test_fit_floor_is_12pt`로 대체해서 지운다.
- import: `from pitchdeck.check import small_runs`, `from pitchdeck.components import add_text, px, set_font`

- [ ] **Step 2: 테스트가 실패하는지 확인한다**

`python -m pytest tests/docs/test_pitchdeck.py -q` → `pitchdeck.check`가 없어 ImportError로 실패해야 한다.

- [ ] **Step 3: 구현한다**
  - `style.py`
    - `MIN_PT = 12.0`으로 바꾼다.
    - `BODY_PT = 12.0`을 추가한다.
  - `components.py`: 아래 크기를 모두 `S.BODY_PT`로 바꾼다. `TABLE_PT` 상수는 지운다.
    - 상자 본문 10
    - 표 `TABLE_PT`
    - 단계 10.5
    - 타일 설명 10
    - 화면 캡션 10
  - `components.py` 캡션 띠
    - `CAPTION_H = 36`을 추가한다.
    - `_screen`: 캡션 높이 31 → `CAPTION_H`, 흰 상자는 `y + CAPTION_H`부터, 그림은 `y + CAPTION_H + 4`부터 그린다.
  - `build.py`: 아래 크기를 `S.BODY_PT`로 바꾼다.
    - 가치 띠 10.5
    - 표지 카드 설명 9.5
    - 표지 하단 줄 10. y=600이라 틀이 아니다(내 판단).
    - 결론 가치 본문과 평가 기준(`need_height` 포함) 10.5
  - 장의 틀(`_frame` 라벨·쪽 번호·출처, 결론과 구분 장의 쪽 번호)은 그대로 둔다.
  - `check.py`
    - `small_runs`는 shape의 top이 50px 미만이거나 682px 이상이면 건너뛴다.
    - 텍스트 상자와 표 셀의 run을 모두 순회한다.
    - `build()`는 `prs.save` 직전에 `small_runs`를 호출한다.

- [ ] **Step 4: 테스트가 통과하는지 확인한다**

`python -m pytest tests/docs/test_pitchdeck.py -q` → 모두 통과해야 한다.

이 시점에는 실제 장표 빌드가 넘침으로 실패하는 것이 정상이다. Task 5에서 맞춘다. `tests/docs/test_capstone_pitch.py`는 빌드하지 않으므로 계속 통과해야 한다.

- [ ] **Step 5: 린트를 돌리고 커밋한다**

`git commit -m "feat(deck): 내용 글씨 12pt 하한과 빌드 검사"`

---

### Task 2: row 칸 폭 비율(`widths`)

**Files:**
- Modify: `docs/deck/tools/pitchdeck/components.py`(`_stack`의 row 분기)
- Test: `tests/docs/test_pitchdeck.py`

**Interfaces:**
- Produces: row 부품의 선택 키 `widths: list[float]`
  - 칸 폭 = (전체 폭 − `ROW_GAP` × (칸 수 − 1)) × 비율 / 비율 합
  - 키가 없으면 지금처럼 같은 폭으로 나눈다.

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
def test_layout_row_widths_follow_ratio():
    row = {"type": "row", "h": 100, "widths": [2, 1], "parts": [{"type": "box", "text": "a"}, {"type": "box", "text": "b"}]}
    (_, (x1, _, w1, _)), (_, (x2, _, w2, _)) = layout_body([row], where="t")
    assert (x1, round(w1, 2), round(x2, 2), round(w2, 2)) == (48, 778.67, 842.67, 389.33)
```

- [ ] **Step 2: 테스트가 실패하는지 확인한다**

`python -m pytest tests/docs/test_pitchdeck.py::test_layout_row_widths_follow_ratio -q` → 같은 폭(576)으로 나뉘어 실패해야 한다.

- [ ] **Step 3: `_stack`의 row 분기에서 `part.get("widths")` 비율로 칸 폭과 x를 누적 계산하도록 바꾼다**

- `widths` 길이가 칸 수와 다르면 `DeckBuildError(f"{where}: row widths 개수가 칸 수와 다릅니다")`를 낸다.

- [ ] **Step 4: 테스트가 통과하는지 확인한다**

`python -m pytest tests/docs/test_pitchdeck.py -q` → 모두 통과해야 한다.

- [ ] **Step 5: 커밋한다**

`git commit -m "feat(deck): row 칸 폭 비율 widths"`

---

### Task 3: 본편 재구성(새 장, 이동, 삭제, 순서 수정)

**Files:**
- Modify: `docs/deck/capstone-pitch.yaml`
- Test: `tests/docs/test_capstone_pitch.py`

**Interfaces:**
- Consumes: Task 2의 row `widths`(thesis 첫 행)
- Produces: 장 id `thesis`, `principles`, `ops`, `tech-diff`. 이 id는 Task 4의 참조 테스트가 쓴다.
  - `why-amalend`, `ap-principles`, `ap-ops`는 없어진다.

이 Task는 YAML 구조와 노트를 바꾼다. 12pt에 맞추는 일은 Task 5에서 한다. 새 장도 처음부터 설계 6장의 분량에 맞게 쓴다.

- [ ] **Step 1: 테스트 불변식을 새 구성으로 바꾸고, 새 테스트를 더한다**
  - `MAIN_ORDER`: 설계 6.1의 표 순서를 그대로 쓴다.
    - 1막: cover, summary, video-intro, thesis, market-gap, why-hard, why-now
    - 2막: solution, principles, journey, agents, before-after
    - 3막: 그대로
    - 4막: architecture, policy-engine, grounded-opinion, post-loan-monitoring, responsible-ai, ops, tech-diff, ms-tech-summary
    - 5막: 그대로
  - `COVERAGE`
    - `3: "thesis"`, `7: "principles"`, `36: "ops"`
    - 키 6을 지운다.
  - `test_every_source_slide_has_a_home`: 기대값을 `set(range(1, 41)) - {6}`로 바꾼다. 주석에 "사업 대안 비교는 사용자 결정으로 제외"라고 적는다.
  - `NEW_SLIDES`에 `"thesis"`, `"tech-diff"`를 더한다.
  - `CONSOLE`: `"ap-ops"` → `"ops"`
  - `test_timing_targets`
    - 본편: `47 * 60 <= main <= 49 * 60`
    - 막별 목표: `{1: 8, 2: 7, 3: 14, 4: 11, 5: 8}`
  - 새 테스트

```python
def test_journey_policy_before_opinion():
    j = {s["id"]: s for s in load()["slides"]}["journey"]
    steps = [i["text"] for p in parts(j["body"]) if p["type"] == "steps" for i in p["items"]]
    rows = [r[0] for p in parts(j["body"]) if p["type"] == "table" for r in p["rows"][1:]]
    for seq in (steps, rows):
        assert seq.index("④ 정책 판정") < seq.index("⑤ 심사 의견")
    body = notes_body(j)
    assert body.index("룰셋") < body.index("분석가")


def test_removed_slide_facts_kept():
    main, _ = split(load()["slides"])
    qa = "\n".join(line for s in main for line in (s.get("notes") or "").splitlines() if QA_PREFIX in line)
    assert all(f in qa for f in ("22.2%", "84.7%", "$3,500"))


def test_no_bridge_to_removed_slide():
    main, _ = split(load()["slides"])
    assert [s["id"] for s in main if "다른 길" in notes_body(s)] == []
```

- [ ] **Step 2: 테스트가 실패하는지 확인한다**

`python -m pytest tests/docs/test_capstone_pitch.py -q` → `MAIN_ORDER`, coverage, timing, journey, bridge 테스트가 실패해야 한다.

- [ ] **Step 3: thesis를 만든다(video-intro 뒤, market-gap 앞, act 1)**
  - 설계 6.2를 따른다. 원문은 `capstone-1215.pptx` 3장이다.
  - 첫 부품: `{type: row, widths: [2.1, 1], parts: [표, 상자]}`
  - 가치 띠는 `{label: "기술 가치", text: …}`로 쓴다.
  - 원래 문장에서 '합성' 두 곳만 뺀다.
  - 노트는 약 500자로 쓴다. '합성'이라는 말은 쓰지 않는다.

- [ ] **Step 4: solution을 다시 쓰고 why-amalend를 지운다**
  - solution은 설계 6.3을 따른다.
    - 위: 속도 타일 또는 요지. "약 2주 → 자동 구간 p95 약 2.9분"
    - 본문: 4열 7행 업무 변화 표
    - 가치 띠: `{label: "비즈니스 가치", …}`
  - solution 노트
    - 데이터 설명 단락을 업무 변화 설명으로 바꾼다.
    - 마지막 다리 문장은 principles로 잇는다.
    - 지금 노트의 `질의응답 참고:` 줄은 남긴다. 마켓 지표·규칙 세부가 그 줄에 있다.
  - why-amalend 장을 지운다.
  - 그 장의 노트 `질의응답 참고:` 내용과 A/B/C/D 비교 요지는 tech-diff 노트의 `질의응답 참고:` 줄로 옮긴다.
    - 옮길 사실: 22.2%, 84.7%, 문헌 가정 $3,500·약 2주, B 대조군 권고, ADR-003, business-case.md
  - 다른 장 노트의 "다른 길과 비교" 다리 문장을 없앤다.

- [ ] **Step 5: principles를 본편으로 옮긴다(solution 뒤, act 2)**
  - `ap-principles` 블록을 옮긴다.
    - id를 `principles`로 바꾼다.
    - `optional`을 지우고 `act: 2`를 넣는다.
  - 노트를 본편 발표 말투로 다시 쓴다(약 1분 30초).
    - "질의응답 요지입니다…" 말투를 없앤다.
    - 마지막 문장은 journey로 이어지는 다리로 쓴다("그럼 신청 한 건이 … 보겠습니다" 계열).
  - 화면 수치가 출처 검사(`test_main_figures_come_from_sources`)를 통과해야 한다. 통과하지 못하는 수치는 노트의 `질의응답 참고:` 줄로 옮긴다.
  - 화면과 노트 본문에 실행 ID가 없어야 한다.

- [ ] **Step 6: journey 순서를 바로잡는다**
  - steps: ④ 정책 판정(code) → ⑤ 심사 의견(ai)
  - 표: 두 행의 순서와 번호를 바꾼다.
  - 노트: "…YAML 룰셋이 판정하고, 분석가 에이전트가 의견을 쓰면 독립 검토자가 근거를 검증하고, 심사역이 결정합니다" 순서로 고친다.
  - 다른 장에 "의견 → 판정" 순서로 쓴 곳이 있는지 `grep`으로 찾아 고친다.
    - 검색어: `의견.{0,30}판정`
    - 범위: 화면과 노트
    - 코드의 실제 순서는 `src/orchestrator/journey/orchestration.py` 238행 `evaluate_policy`, 278행 `assess_credit`이다.

- [ ] **Step 7: ops를 본편으로 옮기고 tech-diff를 만든다(act 4, responsible-ai 뒤)**
  - ops
    - `ap-ops` 블록을 옮긴다. id는 `ops`로 바꾸고, `optional`을 지우고 `act: 4`를 넣는다.
    - 노트를 발표 말투로 다시 쓴다(약 1분 15초).
  - tech-diff
    - 설계 6.5의 다섯 줄 비교표를 만든다. 열: 흔한 방식 / AMALend / 증거
    - 증거 칸은 반드시 `"{본편 장 번호}장 · {증거 문구}"` 형식으로 쓴다. Task 4의 참조 테스트가 장 번호를 읽는다.
    - 줄별 증거 장(id)

      | 줄 | 증거 장 |
      |---|---|
      | LLM 점수 | policy-engine |
      | 의견 노출 | grounded-opinion |
      | 경보 재량 | post-loan-monitoring |
      | SaaS | architecture |
      | 블랙박스 | ops |

    - 노트는 약 1분 30초로 쓰고, Step 4에서 옮긴 `질의응답 참고:` 줄을 붙인다.
  - responsible-ai, ops, tech-diff, ms-tech-summary 노트의 다리 문장이 새 순서대로 이어지게 고친다.

- [ ] **Step 8: 테스트가 통과하는지 확인한다**

`python -m pytest tests/docs/test_capstone_pitch.py -q` → 모두 통과해야 한다.

timing이 어긋나면 새 장 노트 길이만 조정한다. 기존 장 노트는 그대로 둔다.

- [ ] **Step 9: 커밋한다**

`git commit -m "feat(deck): 원래 3장·설계 원칙·운영 관측·기술 차별점을 본편에, 대안 비교 제외"`

---

### Task 4: 장 번호 참조 갱신

**Files:**
- Modify: `docs/deck/capstone-pitch.yaml`
  - summary 표, why-hard 표, tech-diff 증거 칸, closing rubric, ap-divider 부제, ap-rubric 표, 인라인 "부록 A○"·"한계 A○"
- Test: `tests/docs/test_capstone_pitch.py`

**Interfaces:**
- Consumes: Task 3의 장 id와 순서

- [ ] **Step 1: 참조 테스트를 쓴다**
  - `pages(slides) -> dict[str, str]`
    - 본편 장 id는 `"N"`(1부터)으로 바꾼다.
    - 부록 장 id는 `"A{n}"`으로 바꾼다. 구분 장은 빼고, 부록 첫 장이 A1이다.
  - `expect(tokens, pg) -> list[str]`
    - 토큰이 id이면 `pg[id]`로 바꾼다.
    - 토큰이 `(a, b)`이면 `f"{pg[a]}–{pg[b]}"`로 바꾼다.
  - `refs(cell) -> list[str]`
    - `·`로 나눈 각 조각의 앞머리에서 `re.match(r"(?:부록\s*)?(A?\d+(?:–A?\d+)?)(?![\d%.,])", seg.strip())`를 모은다.
    - 매치가 없는 조각은 버린다.

```python
TABLE_REFS = {  # (장 id, 첫 칸, 열 번호): 가리키는 장
    ("summary", "1 · 문제와 기회", 1): [("video-intro", "why-now")],
    ("summary", "2 · AMALend 해법", 1): [("solution", "before-after")],
    ("summary", "3 · 실제로 돌아갑니다", 1): [("video-snackbox", "post-loan-watch")],
    ("summary", "4 · 기술", 1): [("architecture", "ms-tech-summary")],
    ("summary", "5 · 가치와 제안", 1): [("lender-value", "closing")],
    ("why-hard", "성장 담당", 2): ["thesis", "market-gap", "lender-value"],
    ("why-hard", "신용 위험 담당", 2): ["journey", "policy-engine", "responsible-ai"],
    ("why-hard", "심사역", 2): [("demo", "console-evidence-decision"), "grounded-opinion"],
    ("why-hard", "감사·규제", 2): ["console-evidence-decision", "responsible-ai"],
    **{("tech-diff", row, 2): [sid] for row, sid in TECH_DIFF_EVIDENCE.items()},
    **{("ap-rubric", c, 1): m for c, (m, _) in RUBRIC.items()},
    **{("ap-rubric", c, 2): a for c, (_, a) in RUBRIC.items()},
}
# 평가 기준: (본편, 부록) — closing은 둘을 이어 붙인 순서
RUBRIC = {
    "C1 사업 가치·문제 정의": ([("thesis", "why-now"), "solution", ("lender-value", "three-parties")], ["ap-scenes"]),
    "B3 데모·실화면": ([("video-snackbox", "video-toyland"), "demo", ("console-cashflow", "console-evidence-decision"),
                     ("video-postloan", "post-loan-watch"), "ops"], []),
    "A1 아키텍처·확장성": (["architecture"], ["ap-network", "ap-components", ("ap-orchestration", "ap-orchestration-2")]),
    "A2 기술 선택·트레이드오프": (["principles", "tech-diff", "ms-tech-summary"], [("ap-ms-compute", "ap-ms-foundry")]),
    "A3 보안·책임 AI": (["policy-engine", "responsible-ai", "adoption"],
                    ["ap-network", "ap-keyless", "ap-consent", "ap-limits"]),
    "A4 구현 완성도": (["journey", "agents", ("demo", "console-evidence-decision")], ["ap-dev-process", "ap-iac"]),
    "A5 운영·비용": (["ops", "lender-value"], ["ap-cost", "ap-iac"]),
    "A6 AI 설계·평가": (["grounded-opinion", "post-loan-monitoring", "poc"], [("ap-quality", "ap-quality-2")]),
    "A7 자율·오케스트레이션": (["principles", "journey", "agents"], [("ap-orchestration", "ap-orchestration-2")]),
    "B6 · B7 · D 가치 요약·실전 원칙": (["summary", "ms-tech-summary", "closing"],
                                  [("ap-dev-process", "ap-quality-2"), "ap-section-d"]),
}
INLINE_REFS = {"장면별 판정·사유 코드는 부록 ": "ap-scenes", "정책 서킷 브레이커는 프로세스 단위(한계 ": "ap-limits"}
```

  - 모듈 안 정의 순서: `TECH_DIFF_EVIDENCE` → `RUBRIC` → `TABLE_REFS`
  - `TECH_DIFF_EVIDENCE`: Task 3 Step 7 표의 "흔한 방식" 칸 문장 → 증거 장 id. 실제 표의 첫 칸 문장을 키로 쓴다.
  - 테스트 세 개
    - `test_table_page_refs`: `TABLE_REFS`의 모든 항목에서 `refs(셀) == expect(토큰)`이 성립한다.
    - `test_closing_rubric_refs`: closing의 각 rubric `where`에서 `refs == expect(본편 + 부록)`이 성립한다. closing rubric의 criterion 이름은 `RUBRIC` 키에서 `B6 · B7 · D`를 `B6·B7·D`로 바꾼 값과 맞춘다.
    - `test_appendix_inline_refs`
      - ap-divider 부제에 `f"대응표는 {pg['ap-rubric']}"`가 있다.
      - `INLINE_REFS`의 각 접두어 뒤에 `pg[id]`가 온다.
  - 참조 셀에서 장 번호 뒤 라벨에는 숫자를 쓰지 않는다. 예: "10 에이전트 9종" → "11 에이전트"

- [ ] **Step 2: 테스트가 실패하는지 확인한다**

`python -m pytest tests/docs/test_capstone_pitch.py -k refs -q` → 옛 번호 때문에 실패해야 한다.

- [ ] **Step 3: YAML 참조를 고친다**
  - summary 표
    - "장" 열을 고친다.
    - "보여 드리는 것" 열 2막은 "심사 업무 변화, 설계 원칙, 대출 여정, 에이전트 9종, Before/After"로 바꾼다.
    - 4막에는 "운영 관측, 기술 차별점"을 더한다.
  - why-hard "답하는 장"
  - tech-diff 증거 칸
  - closing rubric
  - ap-divider 부제
  - ap-rubric 표
    - B3 부록 칸은 "—"로 둔다.
    - 라벨은 장 이름으로 쓴다.
  - 인라인 "부록 A○", "한계 A○"
  - 노트에서 장 번호를 말하는 곳이 있으면 함께 고친다. 검색어: `\d+장[^면]`, `A\d+`. "현행 N장"은 바꾸지 않는다.

- [ ] **Step 4: 테스트가 통과하는지 확인한다**

`python -m pytest tests/docs/test_capstone_pitch.py -q` → 모두 통과해야 한다.

- [ ] **Step 5: 커밋한다**

`git commit -m "fix(deck): 재구성에 맞춰 장 번호 참조 갱신"`

---

### Task 5: 장표 전체를 12pt에 맞추고 빌드·렌더 QA·README

**Files:**
- Modify: `docs/deck/capstone-pitch.yaml`(넘치는 장의 문장)
- Modify: `tests/docs/test_capstone_pitch.py`
- Regenerate: `docs/deck/capstone-pitch.pptx`, `docs/deck/capstone-pitch.script.md`
- Modify: `README.md` 75행

**Interfaces:**
- Consumes
  - Task 1의 `build()` 12pt 강제
  - Task 3·4의 구성

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
def test_deck_builds_at_12pt(tmp_path):
    from pitchdeck import build
    assert build(SPEC, out_dir=tmp_path).slides == 54
```

- `test_content_density`의 범위를 `200 <= v <= 500`으로 바꾼다.

- [ ] **Step 2: 테스트가 실패하는지 확인한다**

`python -m pytest tests/docs/test_capstone_pitch.py -k "12pt or density" -q` → 넘침 `DeckBuildError` 때문에 실패해야 한다.

- [ ] **Step 3: 넘친 장을 하나씩 줄인다**
  1. 임시 빌드를 돌린다.

     ```
     $env:PYTHONIOENCODING='utf-8'; $env:PYTHONPATH='docs/deck/tools'; python -m pitchdeck docs/deck/capstone-pitch.yaml --out $env:TEMP\pitch
     ```

  2. 오류 메시지에 나온 장을 줄이고 다시 빌드한다. 오류가 없어질 때까지 반복한다.
  3. 줄이는 순서(설계 6.6)
     1. 수식어
     2. 괄호 세부
     3. 코드 식별자
     4. 덜 중요한 bullet
  4. 지킬 것
     - 뺀 사실이 노트 본문에 없으면 `질의응답 참고:` 줄로 옮긴다.
     - 제목과 근거의 뼈대는 남긴다.
     - 표의 열 수는 유지한다.
     - 콘솔 캡션은 한 줄로 줄인다.
     - `h:`는 다시 나눠도 된다.
  5. 밀도 200\~500을 맞출 수 없는 장이 있으면, 실측값에 맞춰 범위를 조정하고 테스트 주석에 이유를 적는다.

- [ ] **Step 4: 테스트와 린트를 확인한다**
  - `python -m pytest tests/docs -q` → 모두 통과해야 한다.
  - `python -m ruff check docs/deck/tools tests/docs` → 통과해야 한다.

- [ ] **Step 5: 렌더해서 화면을 확인한다**
  - 임시 pptx(`$env:TEMP\pitch\capstone-pitch.pptx`)를 `msdeck-msdeck_render`로 렌더한다. 저장소 경로를 렌더하면 `_render` 폴더가 저장소 안에 생기므로 쓰지 않는다.
  - 54장을 모두 본다. 다음이 없어야 한다.
    - 글이 상자 밖으로 넘치거나 잘림
    - 빈 상자
    - 글자 겹침
  - thesis, solution, principles, journey, ops, tech-diff, summary는 하나씩 자세히 본다.
  - 문제가 있으면 YAML을 고치고 Step 4로 돌아간다.

- [ ] **Step 6: 저장소 산출물을 다시 만들고 README를 고친다**
  - 저장소 빌드로 `capstone-pitch.pptx`와 `capstone-pitch.script.md`를 다시 만든다.
  - README 75행을 고친다.
    - "본편 35장 · 부록 19장, 총 54장"
    - 본편 발표 시간: script.md의 "본편 예상" 값(약 48분)과 말·영상 내역
    - "내용 글씨 12pt 이상"을 더한다.

- [ ] **Step 7: 커밋한다**

`git commit -m "feat(deck): 장표 전체 12pt 맞춤과 산출물 재생성"`
