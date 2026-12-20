# AMALend 피치 장표 1219 스타일 재생성 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** PR #133의 피치 장표를 1219 청록 스타일과 정보 밀도로 다시 만든다. 본편 32장(최대 40장)과 부록 21장으로 구성하고, 영상 자리 4장을 둔다. 전체 발표 시간은 45분이다.

**Architecture:** python-pptx로 만든 전용 생성기 `docs/deck/tools/pitchdeck/`가 내용 YAML 하나(`docs/deck/capstone-pitch.yaml`, 새 스키마)를 읽는다. 생성기는 1219의 틀(라벨·제목·요지·몸통·가치 띠)과 부품을 편집 가능한 기본 개체로 그린다. 글이 넘칠 것 같으면 글씨를 줄이고, 그래도 넘치면 빌드를 실패시킨다. 노트를 모아 대본 `capstone-pitch.script.md`를 쓰고, 분당 글자 수로 막별 시간을 추정한다.

**Tech Stack:** Python 3.12, python-pptx ≥ 1.0, PyYAML, pytest, `msdeck_render`(시각 QA에만 쓴다)

**Spec:** `docs/superpowers/specs/2026-12-19-capstone-pitch-1219-style-design.md`. 선행 설계는 `docs/superpowers/specs/2026-12-19-capstone-pitch-deck-design.md`이고, 그 결정 1\~11 가운데 스타일을 뺀 나머지는 유지된다.

## Global Constraints

- 모든 텍스트의 글꼴은 `Malgun Gothic`이다. 라틴(`a:latin`)과 동아시아(`a:ea`) 둘 다 설정한다.
- 좌표는 1280×720 px 프레임 기준이다. 1px = 9525 EMU이고, 슬라이드는 12192000×6858000 EMU다.
- 색(설계 9장):
  - `0B3C49` 짙은 청록, `0E7C86` 청록
  - `1E2A30` 본문, `5B6770` 회색, `C9D6D9` 테두리
  - `F4F8F8` 연회색, `E6F4F1` 민트
  - `FDF3DC` 크림, `D98E04` 앰버, `8A5A00` 갈색
  - 짙은 장: `124F5E` 카드, `FFD58A` 금색, `7FD1C7` 라벨, `CFE6EA` 본문, `B7D5DA` 카드 설명, `A9C4CA` 쪽 번호
- 글씨 크기:
  - 본문 글씨는 9pt 밑으로 내려가지 않는다. 예외는 하단 줄 8pt뿐이다.
  - 넘칠 것 같으면 0.5pt씩 줄인다. 9pt에서도 넘치면 `DeckBuildError`를 내고, 오류에 장 번호와 id, 부품을 적는다.
- 본편 표면에 쓰면 안 되는 것:
  - 실행 ID(`load-…`, `job-eval-…`), `n=` 표기, 커밋 해시
  - `[합성 실측]` 같은 대괄호 라벨
  - "합성"이라는 말. 예외는 `poc` 장뿐이다.
  - "합성"은 노트에도 `cover`와 `poc`에만 쓴다.
  - 근거 ID는 노트의 `질의응답 참고:` 줄과 부록으로 보낸다.
- 하단 왼쪽에 합성 데이터 문구를 넣지 않는다. 하단 오른쪽에는 `AMALend · AMA Capstone`만 쓴다.
- 승인 확대 장면은 4개다(O1·O2·O3·O6). O5는 거절이 유지된다.
- 고객은 "대출 기관" 또는 "파트너 금융기관"이라고 부른다. 제품명과 Azure 서비스명은 영문 그대로 둔다. "결재"라는 말, 노트의 "CBO·CRO께"라는 말은 쓰지 않는다.
- 수치는 PR #133 yaml, `capstone-1215.pptx`, `capstone.script.md`에 있는 것만 쓴다.
- 애니메이션은 넣지 않는다. 영상 파일도 넣지 않고, 영상 자리만 둔다.
- 대본 Markdown에서는 표 안의 `|`를 `\|`로, 범위 물결표를 `\~`로 쓴다.
- 커밋 trailer:
  - `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`
  - `Copilot-Session: 1c1ff04f-5e96-4354-9214-5507c75e1267`
- PowerShell에서 한글이 깨지므로 `$env:PYTHONIOENCODING='utf-8'`을 설정한다. 긴 출력은 파일로 받아 읽는다.

## Review Focus

1. **띄어쓰기 단위 줄바꿈:** PowerPoint는 한글도 어절 단위로 줄을 바꾼다. 글자 폭만 더하면 줄 수를 적게 잡아 넘침을 놓친다. 그래서 공백 기준의 탐욕적 줄바꿈으로 셈한다. Task 1 `test_fit_wraps_on_spaces`가 확인한다.
2. **줄이 많은 표:** 부록 장면 표처럼 행이 많은 표가 틀 아래로 빠져나가면 안 된다. 조용히 넘치지 말고 장 번호와 함께 실패해야 한다. Task 2 `test_table_overflow_names_slide`가 확인한다.
3. **너무 넓거나 긴 화면 캡처:** 비율을 유지하면서 틀 안에 들어가야 한다. Task 2 `test_fit_image_keeps_aspect`가 확인한다.
4. **영상 자리:** 파일 이름과 길이가 틀리거나 길이 형식이 잘못되면 안 된다. 4개 파일과 길이가 정확해야 하고, 잘못된 `m:ss`는 빌드 실패로 끝나야 한다. Task 3 `test_video_placeholder`와 `test_bad_duration_fails`, Task 7 `test_video_slides`가 확인한다.
5. **본편 표면의 라벨 누출:** 밀도를 높이다 보면 `[합성 실측]`이나 근거 ID가 다시 들어가기 쉽다. Task 4 `test_no_bracket_labels_in_main`과 `test_no_run_ids_in_main`이 확인한다.

---

## 파일 구조

| 파일 | 책임 |
|---|---|
| `docs/deck/tools/pitchdeck/__init__.py` | `build`, `DeckBuildError` 공개 |
| `docs/deck/tools/pitchdeck/style.py` | 색·좌표·글씨 크기 상수(설계 9장) |
| `docs/deck/tools/pitchdeck/components.py` | 글 넘침 추정, 텍스트·도형 기본 함수, body 배치와 부품 7종 |
| `docs/deck/tools/pitchdeck/build.py` | YAML 로드, 장 종류 5종 그리기, 노트, 시간 추정, 대본 |
| `docs/deck/tools/pitchdeck/__main__.py` | CLI |
| `tests/docs/test_pitchdeck.py` | 생성기 단위 테스트(작은 픽스처 스펙) |
| `tests/docs/test_capstone_pitch.py` | 내용 불변식(새 스키마로 다시 씀) |
| `docs/deck/capstone-pitch.yaml` | 내용(새 스키마로 다시 씀) |
| `pyproject.toml` | `python-pptx>=1.0`을 dev에 추가하고, pythonpath에 `docs/deck/tools` 추가 |
| `README.md:75` | 장수·시간·생성 명령 |

## YAML 스키마(모든 태스크 공통)

```yaml
deck:
  title: "AMALend — 마켓 셀러 대출을 여는 에이전틱 심사 플랫폼"
  footer: "AMALend · AMA Capstone"
  output: capstone-pitch.pptx      # 대본은 같은 stem + .script.md
  duration_min: 45
  chars_per_min: 337               # PR #133 본편 노트 14,363자(공백 제외) ÷ 42분 37초
  assets: assets                   # 스펙 파일 기준 상대 경로 또는 절대 경로
slides:
  - id: market-gap
    kind: content                  # cover | content | video | divider | closing
    act: 1                         # 본편만, 1~5
    section: 문제와 기회            # 라벨은 "NN · 문제와 기회"(부록은 "A3 · 부록 · …")
    title: "…"
    lead: "…"                      # 한 줄 요지
    body: [부품, …]                # 한 칸(1184px). 두 칸이면 {left: [...], right: [...]}
    value: "…"                     # 문자열이면 막에 따라 라벨을 정한다. {label, text}로 덮어쓸 수 있다
    optional: true                 # 부록 장
    notes: |
      …
      질의응답 참고: …
```

부품은 모두 `type`을 가진다. `h`(px)는 생략할 수 있다.

| type | 필드 |
|---|---|
| `heading` | `text` |
| `box` | `style: plain\|value\|warn`, `title`, `items: [str]` 또는 `text` |
| `table` | `rows: [[머리…], [행…]…]`(첫 행이 머리줄), `widths: [비율…]`(선택) |
| `steps` | `items: [{text, role: ai\|code\|human\|neutral}]` |
| `screen` | `file`, `caption` |
| `tiles` | `style: cream\|mint`, `items: [{value, label}]`(2\~4개) |
| `image` | `file` |
| `row` | `parts: [부품…]`. 부품들을 가로로 같은 높이에 나란히 놓는다 |

그 밖의 장 종류:

- `cover`: `label`, `title`, `subtitle`, `desc`, `cards: [{value, label, desc}×4]`, `bottom`
- `video`: `section`, `title`, `file`, `duration: "m:ss"`
- `divider`: `title`, `subtitle`
- `closing`: `label`, `title`, `values: [{title, text}×4]`, `rubric: [{criterion, where}]`, `ask`

---

### Task 1: 스타일 토큰, 넘침 추정, 내용 장 틀

**Files:**
- Create: `docs/deck/tools/pitchdeck/__init__.py`, `style.py`, `components.py`, `build.py`, `__main__.py`
- Modify: `pyproject.toml:20-28,37`
- Test: `tests/docs/test_pitchdeck.py`

**Interfaces:**
- Produces:
  - `style.C: dict[str, str]`. 키와 값:
    - `dark`=`0B3C49`, `teal`=`0E7C86`
    - `ink`=`1E2A30`, `gray`=`5B6770`, `line`=`C9D6D9`
    - `pale`=`F4F8F8`, `mint`=`E6F4F1`
    - `cream`=`FDF3DC`, `amber`=`D98E04`, `brown`=`8A5A00`
    - `card`=`124F5E`, `gold`=`FFD58A`
    - `d_label`=`7FD1C7`, `d_body`=`CFE6EA`, `d_card`=`B7D5DA`, `d_page`=`A9C4CA`
    - `white`=`FFFFFF`
  - `style` 상수:
    - `FONT = "Malgun Gothic"`, `EMU_PER_PX = 9525`
    - `LEFT = 48`, `WIDTH = 1184`, `BODY_TOP = 150`, `BODY_BOTTOM = 600`, `GAP = 12`
    - `COL_LEFT_W = 470`, `COL_GAP = 20`, `COL_RIGHT_W = 694`
    - `MIN_PT = 9.0`, `STEP_PT = 0.5`, `LINE = 1.25`, `PAD = 8`
    - `ACT_VALUE_LABEL = {1: "비즈니스 가치", 2: "기술 가치", 3: "기술 가치", 4: "기술 가치", 5: "비즈니스 가치"}`, `APPENDIX_VALUE_LABEL = "요점"`
  - `components.DeckBuildError(Exception)`
  - `components.text_em(text: str) -> float`: 한글·한자·전각은 1.0em, 그 밖의 글자는 0.55em이다.
  - `components.count_lines(text: str, width_px: float, size_pt: float) -> int`: 줄바꿈(`\n`)마다 단락을 나누고, 단락마다 공백 기준 탐욕적 줄바꿈으로 줄 수를 센다. 한 줄보다 긴 단어는 글자 단위로 자른다. 1em = `size_pt * 96 / 72` px다.
  - `components.fit_size(paragraphs: list[str], w: float, h: float, size: float, *, where: str) -> float`: 좌우·상하에서 안쪽 여백 `PAD`를 빼고(`w-2*PAD`, `h-2*PAD`), 줄 높이 `size*LINE*96/72`로 들어갈 수 있는 가장 큰 크기를 돌려준다(0.5pt 단위, 최소 9pt). 9pt에서도 넘치면 `DeckBuildError(f"{where}: 글이 넘칩니다")`를 낸다.
  - `components.add_text(slide, x, y, w, h, paragraphs: list[str], size: float, *, color: str, bold=False, align="l"|"c"|"r", fill: str|None=None, line: str|None=None, bullets=False) -> Shape`: 모든 run에 `FONT`를 latin·ea·cs로 설정하고, word_wrap을 켠다.
  - `build.build(spec_path: Path, out_dir: Path | None = None) -> BuildResult`
  - `BuildResult(pptx: Path, script: Path, slides: int, seconds: dict[str, float])`. `seconds`의 키는 `"1"`\~`"5"`, `"main"`, `"speech"`, `"video"`다.
  - `build.section_label(no: int, slide: dict, appendix_no: int | None) -> str`

- [ ] **Step 1: 의존성과 경로를 추가한다.**
  - `pyproject.toml` dev에 `"python-pptx>=1.0",`를 넣는다.
  - `pythonpath = ["src", "src/orchestrator", "docs/deck/tools"]`로 바꾼다.

- [ ] **Step 2: 실패하는 테스트를 쓴다.**
  - 테스트 픽스처 `spec(tmp_path, slides)`를 만든다.
    - 덱 설정에 `assets`를 `ROOT/"docs/deck/assets"`의 절대 경로로 넣고, `output: out.pptx`, `chars_per_min: 337`로 둔다.
    - yaml을 `tmp_path/"s.yaml"`에 쓰고 `build`를 실행한 뒤 `Presentation`을 돌려준다.
  - `CONTENT`는 `act: 2`, `section: "해법"`, `title`·`lead`·`value`·`notes`를 가진 장이다. body는 box 하나다.

```python
def test_content_frame_style(tmp_path):
    prs = spec(tmp_path, [CONTENT])
    s = prs.slides[0]
    texts = {sh.text_frame.text: sh for sh in s.shapes if sh.has_text_frame}
    title = texts[CONTENT["title"]]
    run = title.text_frame.paragraphs[0].runs[0]
    assert (run.font.size.pt, str(run.font.color.rgb), run.font.bold) == (24, "0B3C49", True)
    assert title.left == 48 * 9525 and title.top == 50 * 9525
    assert 'typeface="Malgun Gothic"' in run._r.xml and "<a:ea " in run._r.xml
    assert "01 · 해법" in texts and "1 / 1" in texts
    tab = texts["기술 가치"]                       # 2막 기본 라벨
    assert (tab.top, str(tab.fill.fore_color.rgb)) == (612 * 9525, "0E7C86")
    assert "AMALend · AMA Capstone" in texts and not any("합성" in t for t in texts)
    assert s.notes_slide.notes_text_frame.text.strip() == CONTENT["notes"].strip()

def test_fit_shrinks_then_fails():
    assert 9 <= fit_size(["가" * 60], 400, 60, 12, where="x") < 12
    with pytest.raises(DeckBuildError, match="x"):
        fit_size(["가" * 400], 200, 30, 12, where="x")

def test_fit_wraps_on_spaces():
    # 폭 6em에 4em 어절: 글자 폭 합(17.65em)으로는 3줄이지만 어절 단위로는 4줄
    assert count_lines("가나다라 마바사아 자차카타 파하가나", 6 * 16, 12) == 4
```

- [ ] **Step 3: 테스트를 돌려 실패를 확인한다.**
  - 실행: `pytest tests/docs/test_pitchdeck.py -q`
  - 기대: `ModuleNotFoundError: pitchdeck`

- [ ] **Step 4: `style.py`, `components.py`(위 함수들), `build.py`를 구현한다.**
  - `build.py`는 `kind: content`의 틀과 notes까지만 그린다. 위치는 설계 9장과 같다.
    - 라벨: (48,24) 10pt 굵게 teal
    - 쪽 번호: (1136,24,96×20) `n / N` 10pt gray, 오른쪽 정렬
    - 제목: (48,50,1184×53) 24pt 굵게 dark
    - 요지: (48,106,1184×29) 12pt gray
    - 가치 띠: 바탕 (48,612,1184×60) mint. 탭 (48,612,130×60) teal, 흰 12pt 굵게, 가운데 정렬. 본문 (186,612,1036×60) 10.5pt dark
    - 하단: (900,682,332×16) 8pt gray, 오른쪽 정렬
  - 제목과 요지에도 `fit_size`를 쓴다.
  - 라벨 번호: 본편은 장 순번 `NN`이다. `divider` 다음 장부터는 `A{k} · 부록 · {section}`이다.
  - `__main__.py`:
    - 사용법: `python -m pitchdeck SPEC [--out DIR]`
    - 성공하면 `N장 · 본편 mm분 ss초 → 경로`를 출력한다.
    - `DeckBuildError`가 나면 stderr에 메시지를 쓰고 종료 코드 1로 끝낸다.

- [ ] **Step 5: 테스트를 돌려 통과를 확인한다.**
  - 실행: `pip install -e ".[dev]" -q; pytest tests/docs/test_pitchdeck.py -q; ruff check docs/deck/tools tests/docs`
  - 기대: 3 passed. ruff 오류 없음.

- [ ] **Step 6: 커밋한다.**
  - 메시지: `feat(deck): 1219 스타일 피치 장표 생성기 뼈대와 내용 장 틀`

### Task 2: body 배치와 부품 7종

**Files:**
- Modify: `docs/deck/tools/pitchdeck/components.py`, `build.py`
- Test: `tests/docs/test_pitchdeck.py`

**Interfaces:**
- Consumes: Task 1의 `fit_size`, `add_text`, `style`
- Produces:
  - `components.layout_body(body: list | dict, *, where: str) -> list[tuple[dict, tuple[float, float, float, float]]]`
    - list는 x=48, w=1184 한 칸이다. dict는 두 칸이다: `left`는 x=48, w=470, `right`는 x=538, w=694.
    - 칸마다 y 150\~600 안에서 위에서 아래로 쌓고, 간격은 12다.
    - `h`가 있는 부품은 그 높이를 쓰고, 나머지 부품이 남은 높이를 똑같이 나눈다.
    - `row`는 자식 부품들로 펼친다. 같은 y와 h를 쓰고, 폭을 똑같이 나누며, 간격은 16이다.
    - 고정 높이 합이 칸 높이를 넘으면 `DeckBuildError`를 낸다.
  - `components.fit_image(img_w: int, img_h: int, box: tuple) -> tuple[float, float, float, float]`: 비율을 유지한 채 틀 안에서 가운데에 맞춘다.
  - `components.render_part(slide, part: dict, rect: tuple, *, assets: Path, where: str) -> None`. 부품별 규칙:
    - `box`
      - 제목 12pt 굵게, 본문 글머리표 10pt. 둥근 사각형이다.
      - 색(바탕/테두리/제목): `plain`은 pale/line/dark, `value`는 mint/teal/teal, `warn`은 cream/amber/brown이다.
    - `table`
      - 머리줄은 dark 바탕에 흰 굵은 글씨다. 본문은 9.8pt이고, 줄 색은 흰색과 pale을 번갈아 쓴다.
      - 모든 셀을 한 크기로 맞춘다. 행 높이는 셀별 `count_lines`의 최댓값으로 정한다. 높이 합이 h를 넘으면 0.5pt씩 줄이고, 9pt에서도 넘치면 실패한다.
    - `steps`
      - 단계 상자를 가로로 놓고, 상자 사이에 `→`를 둔다. 글씨는 10.5pt 굵게다.
      - 역할별 색(바탕/글씨): `ai`는 mint/teal, `code`는 dark/white, `human`은 cream/brown, `neutral`은 pale/ink다.
    - `screen`
      - 31px dark 머리줄에 캡션을 10pt 흰 굵게 쓰고, 그 아래 이미지를 `fit_image`로 넣는다. 테두리는 line이다.
    - `tiles`
      - 2\~4개 타일을 가로로 놓고 높이는 60이다. 숫자는 14pt 굵게 dark, 설명은 10pt gray다.
      - 바탕/테두리: `cream`은 cream/amber, `mint`는 mint/teal이다.
    - `image`: `fit_image`로 넣는다.
    - `heading`: 12pt 굵게 dark다.
  - 부품마다 `where = f"{no}장 {id} {type}"`로 오류 위치를 적는다.

- [ ] **Step 1: 실패하는 테스트를 쓴다.**

```python
def test_layout_two_columns_split_free_height():
    body = {"left": [{"type": "heading", "text": "a", "h": 24}, {"type": "box", "title": "b", "text": "c"}],
            "right": [{"type": "row", "parts": [{"type": "box", "title": "x", "text": "y"}] * 2}]}
    rects = [r for _, r in layout_body(body, where="t")]
    assert rects[0] == (48, 150, 470, 24) and rects[1] == (48, 186, 470, 414)
    assert rects[2] == (538, 150, 339, 450) and rects[3] == (893, 150, 339, 450)

def test_fit_image_keeps_aspect():
    assert fit_image(2000, 500, (0, 0, 400, 400)) == (0, 150, 400, 100)
    assert fit_image(500, 2000, (0, 0, 400, 400)) == (150, 0, 100, 400)

def test_table_overflow_names_slide(tmp_path):
    rows = [["장면", "설명"]] + [["O1", "정산 대사 0.98 이상 · 현금 전환 10일 이내 " * 3]] * 20
    bad = {**CONTENT, "id": "tbl", "body": [{"type": "table", "rows": rows, "h": 200}]}
    with pytest.raises(DeckBuildError, match="2장 tbl table"):
        spec(tmp_path, [CONTENT, bad])

def test_parts_render_editable(tmp_path):
    body = {"left": [{"type": "steps", "items": [{"text": "분류", "role": "ai"}, {"text": "판정", "role": "code"},
                                                 {"text": "결정", "role": "human"}], "h": 96},
                     {"type": "tiles", "style": "cream", "items": [{"value": "약 2.9분", "label": "p95"}] * 2}],
            "right": [{"type": "screen", "file": "console-tab-policy.png", "caption": "정책 탭"}]}
    s = spec(tmp_path, [{**CONTENT, "body": body}]).slides[0]
    kinds = {sh.shape_type for sh in s.shapes}
    assert MSO_SHAPE_TYPE.PICTURE in kinds
    code = next(sh for sh in s.shapes if sh.has_text_frame and sh.text_frame.text == "판정")
    assert str(code.fill.fore_color.rgb) == "0B3C49"
    assert any(sh.has_text_frame and sh.text_frame.text == "정책 탭" for sh in s.shapes)
```

- [ ] **Step 2: 실패를 확인한다.**
  - 실행: `pytest tests/docs/test_pitchdeck.py -q`
  - 기대: 새 테스트 4개가 `ImportError`나 `KeyError`로 실패한다.

- [ ] **Step 3: `layout_body`, `fit_image`, `render_part`를 구현하고 `build`의 content 그리기에 연결한다.**
  - 이미지 크기는 `PIL.Image`로 읽지 않는다. python-pptx가 픽셀 크기를 주므로 그것을 쓴다(`pptx.parts.image.Image.from_file(path).size`).

- [ ] **Step 4: 통과를 확인한다.**
  - 실행: `pytest tests/docs/test_pitchdeck.py -q`
  - 기대: 7 passed.

- [ ] **Step 5: 커밋한다.**
  - 메시지: `feat(deck): 피치 생성기 body 배치와 부품 7종`

### Task 3: 표지·영상·부록 구분·결론 장, 시간 추정, 대본

**Files:**
- Modify: `docs/deck/tools/pitchdeck/build.py`, `components.py`(필요하면)
- Test: `tests/docs/test_pitchdeck.py`

**Interfaces:**
- Produces:
  - `build.parse_duration(text: str) -> int`: `"m:ss"`를 초로 바꾼다. 형식이 맞지 않으면 `DeckBuildError`를 낸다.
  - `build.speech_seconds(notes: str, cpm: float) -> float`: `질의응답 참고:`로 시작하는 줄을 빼고, 공백을 뺀 글자 수 ÷ cpm × 60이다.
  - `build.slide_seconds(slide: dict, cpm: float) -> float`: 말하는 시간에 video 장의 `duration`을 더한다.
  - `build.timing(spec: dict) -> dict[str, float]`: `BuildResult.seconds`와 같은 키를 쓴다. 본편(`optional`이 아닌 장)만 센다.
  - `build.render_script(spec: dict, seconds: dict) -> str`
- 장 종류별 배치:
  - `cover` / `closing`: 전체 바탕이 dark다.
  - `cover`
    - 라벨: (67,70) 12pt 굵게 d_label
    - 제목: (67,110) 48pt 흰 굵게
    - 부제: (67,190) 22pt 흰 굵게
    - 설명: (67,250,1146×100) 13.5pt d_body
    - 카드 4개: 274×178, x 67/357/647/937, y 394, card 바탕. 숫자 26pt gold, 라벨 12pt 흰 굵게, 설명 9.5pt d_card
    - 아래 줄: y 600, 10pt d_page
  - `closing`
    - 라벨과 제목은 cover와 같은 위치에 둔다. 제목은 32pt다.
    - 왼쪽 가치 카드 4개: (48, 190 + i·104, 610×94), card 바탕. 제목 13pt gold, 본문 10.5pt d_body
    - 오른쪽 평가 기준: x 706, 기준 열 폭 287, 장 열은 x 1003부터 폭 229. y 190부터 시작하고, 행 높이는 `fit_size`로 정한다. 글씨는 10.5pt d_body
    - 결정 요청: (48,620,1184×40) 16pt 흰 굵게
  - `video`
    - 내용 장의 라벨·쪽 번호·제목·하단을 그대로 쓰고, 요지와 가치 띠는 없다.
    - 틀: (240,150,800×450) dark. 가운데에 `▶` 40pt 흰색, 그 아래 `file` 12pt 흰 굵게, `duration` 12pt d_label을 적는다.
  - `divider`
    - 바탕 dark. 제목 (96,280) 40pt 흰 굵게, 부제 16pt d_body
    - 이 장 다음부터를 부록으로 센다.
- 대본(`render_script`):
  - 첫 줄: `# {deck.title} — 발표 대본`
  - 둘째 줄: `{전체}장(본편 {M}장 · 부록 {K}장) · 본편 예상 {mm}분 {ss}초(말 {mm}분 {ss}초 + 영상 {mm}분 {ss}초) · 목표 {duration_min}분`
  - 막별 표: `| 막 | 장 | 예상 |`. 장 id 목록은 `·`로 잇는다.
  - 그다음 장마다 `## {n}. {title}`, `_{mm}분 {ss}초 · {글자 수}자_`, 노트 본문을 쓴다. 부록 장 제목에는 `(부록)`을 붙인다.
  - 표 셀 안의 `|`는 `\|`, `~`는 `\~`로 바꾼다.

- [ ] **Step 1: 실패하는 테스트를 쓴다.**

```python
VIDEO = {"id": "v", "kind": "video", "act": 1, "section": "소개 영상", "title": "AMALend 1분 소개",
         "file": "amalend-missing-beat-3d.en.mp4", "duration": "1:00", "notes": "영상을 보시죠."}

def test_video_placeholder(tmp_path):
    s = spec(tmp_path, [VIDEO]).slides[0]
    texts = [sh.text_frame.text for sh in s.shapes if sh.has_text_frame]
    assert "amalend-missing-beat-3d.en.mp4" in texts and "1:00" in texts and "▶" in texts
    assert "기술 가치" not in texts and "비즈니스 가치" not in texts

def test_bad_duration_fails(tmp_path):
    with pytest.raises(DeckBuildError, match="1장 v"):
        spec(tmp_path, [{**VIDEO, "duration": "60s"}])

def test_appendix_label_and_page(tmp_path):
    div = {"id": "ap", "kind": "divider", "title": "부록", "subtitle": "상세 근거", "optional": True, "notes": "부록"}
    aps = [{**CONTENT, "id": f"ap-{i}", "act": None, "optional": True, "section": f"주제{i}"} for i in range(3)]
    s = spec(tmp_path, [CONTENT, div, *aps]).slides[4]
    texts = [sh.text_frame.text for sh in s.shapes if sh.has_text_frame]
    assert "A3 · 부록 · 주제2" in texts and "5 / 5" in texts and "요점" in texts

def test_timing_and_script(tmp_path):
    cpm = 337
    spec(tmp_path, [CONTENT, VIDEO])
    md = (tmp_path / "out.script.md").read_text(encoding="utf-8")   # 픽스처 output: out.pptx
    talk = (len("".join(CONTENT["notes"].split())) + len("영상을보시죠.")) / cpm * 60
    assert f"본편 예상 {fmt(talk + 60)}" in md and "영상 1분 00초" in md
    assert md.count("\n## ") == 2

COVER = {"id": "c", "kind": "cover", "act": 1, "label": "AMA Capstone", "title": "AMALend", "subtitle": "부제",
         "desc": "설명", "cards": [{"value": "약 2.9분", "label": "속도", "desc": "p95"}] * 4, "bottom": "발표자", "notes": "안녕하세요"}
CLOSING = {"id": "z", "kind": "closing", "act": 5, "label": "결론", "title": "함께 열겠습니다",
           "values": [{"title": "가치", "text": "설명"}] * 4, "rubric": [{"criterion": "기준", "where": "12장"}],
           "ask": "섀도 모드 파일럿에 참여해 주십시오", "notes": "감사합니다"}

def _run(slide, text):
    return next(sh for sh in slide.shapes if sh.has_text_frame and sh.text_frame.text == text).text_frame.paragraphs[0].runs[0]

def test_cover_and_closing(tmp_path):
    cover, closing = spec(tmp_path, [COVER, CLOSING]).slides
    for s in (cover, closing):
        assert str(s.background.fill.fore_color.rgb) == "0B3C49"
        assert not any(sh.has_text_frame and sh.text_frame.text in ("비즈니스 가치", "기술 가치") for sh in s.shapes)
    num = _run(cover, "약 2.9분")
    assert (num.font.size.pt, str(num.font.color.rgb)) == (26, "FFD58A")
    assert _run(closing, CLOSING["ask"]).font.size.pt == 16
```

`fmt(sec)`는 테스트 안에 둔다. 반올림 규칙은 `s = round(sec); f"{s//60}분 {s%60:02d}초"`다. 생성기와 공유하지 않는다.

- [ ] **Step 2: 실패를 확인한다.**
  - 실행: `pytest tests/docs/test_pitchdeck.py -q`
  - 기대: 새 테스트 5개가 실패한다.

- [ ] **Step 3: 장 종류 4종과 `parse_duration`, `speech_seconds`, `slide_seconds`, `timing`, `render_script`를 구현한다.**
  - `build()`는 대본까지 쓴다.
  - 시간 반올림은 초 단위 `round`로 하고, 테스트의 `fmt`와 같은 규칙을 쓴다.

- [ ] **Step 4: 통과를 확인한다.**
  - 실행: `pytest tests/docs/test_pitchdeck.py -q; ruff check docs/deck/tools tests/docs`
  - 기대: 12 passed. ruff 오류 없음.

- [ ] **Step 5: 커밋한다.**
  - 메시지: `feat(deck): 표지·영상·부록·결론 장과 발표 시간·대본`

### Task 4: 내용 불변식 이전과 YAML 1부(표지\~2막)

**Files:**
- Modify (rewrite): `docs/deck/capstone-pitch.yaml`, `tests/docs/test_capstone_pitch.py`

**Interfaces:**
- Consumes: 위 YAML 스키마, `build.timing`, `build.slide_seconds`

**내용 출처:** 쓰기 전에 다음 두 가지를 준비한다.
- `git show 6d2c401:docs/deck/capstone-pitch.yaml > $env:TEMP\pitch-msdeck.yaml`로 예전 yaml을 꺼낸다. 장 메시지, 블록, 노트, 질의응답 참고 줄이 여기에 있다.
- `capstone-1215.pptx`의 장 문구를 python-pptx로 텍스트로 뽑아 1219 밀도의 참고로 쓴다.

**본편 장 순서와 막(32장, 이 순서 그대로):**

| 막 | 장 id | 시간 목표(영상 포함) |
|---|---|---|
| 1 | cover, summary, video-intro, market-gap, why-hard, why-now | 7분(말 약 6분 ≈ 2,020자) |
| 2 | solution, why-amalend, journey, agents, before-after | 7분(≈ 2,360자) |
| 3 | video-snackbox, video-toyland, demo, console-cashflow, console-marketplace, console-policy, console-opinion, console-evidence-decision, video-postloan, post-loan-watch | 14분(영상 7분 05초 + 말 ≈ 2,330자) |
| 4 | architecture, policy-engine, grounded-opinion, post-loan-monitoring, responsible-ai, ms-tech-summary | 9분(≈ 3,030자) |
| 5 | lender-value, poc, three-parties, adoption, closing | 8분(≈ 2,700자) |

이어서 `ap-divider`(divider)를 두고, 그 뒤에 부록 20장을 예전 순서대로(ap-principles … ap-rubric) 놓는다. 영상 장 4개의 값:
- `video-intro`: `amalend-missing-beat-3d.en.mp4`, `1:00`
- `video-snackbox`: `snackbox-loan-e2e-recording-en.mp4`, `1:50`
- `video-toyland`: `toyland-loan-e2e-recording-en.mp4`, `2:24`
- `video-postloan`: `postloan-two-case-demo-en.mp4`, `2:51`

- [ ] **Step 1: `test_capstone_pitch.py`를 새 스키마로 다시 쓴다.**
  - 그대로 유지하는 것:
    - `COVERAGE`, `CONSOLE`, `QA_PREFIX`, `RUN_ID`, `FIGURE`
    - `test_ids_unique`, `test_synthetic_mentioned_only_on_poc`, `test_no_run_ids_in_main`, `test_no_internal_approval_tone`, `test_console_screens_placed`, `test_main_figures_come_from_sources`
  - 바꾸는 것:
    - `NEW_SLIDES`에 video 장 id 4개를 더한다.
    - `split()`은 `kind == "divider"`로 본편과 부록을 나눈다.
    - `NON_SURFACE = {"notes", "id", "kind", "act", "optional", "h", "style", "role", "widths", "type", "duration"}`
    - `DECK_SETTINGS = {"title": "AMALend — 마켓 셀러 대출을 여는 에이전틱 심사 플랫폼", "footer": "AMALend · AMA Capstone", "output": "capstone-pitch.pptx", "duration_min": 45, "chars_per_min": 337}`
    - `test_appendix_is_optional`: 부록 장은 모두 `optional: true`이고 `ap-`로 시작한다. 본편에는 `ap-` 장이 없다.
  - 새로 넣는 테스트:

```python
def test_main_order_and_acts():
    main, _ = split(load()["slides"])
    assert [(s["id"], s["act"]) for s in main] == MAIN_ORDER        # 위 표 32쌍
    assert len(main) <= 40

def test_no_bracket_labels_in_main():
    main, _ = split(load()["slides"])
    hits = [(s["id"], t) for s in main for t in surface(s) if re.search(r"\[[^\]]*(합성|실측|계산|가정|추정)[^\]]*\]", t)]
    assert hits == []

def test_content_density():
    main, _ = split(load()["slides"])
    size = {s["id"]: len("".join("".join(surface(s)).split())) for s in main if s["kind"] == "content"}
    assert {k: v for k, v in size.items() if not 250 <= v <= 700} == {}

def test_every_slide_has_notes():
    assert [s["id"] for s in load()["slides"] if not (s.get("notes") or "").strip()] == []

def test_video_slides():
    v = {s["id"]: (s["file"], s["duration"]) for s in load()["slides"] if s["kind"] == "video"}
    assert v == VIDEOS                                               # 위 4쌍

def test_timing_targets():
    sec = timing(load())
    assert 44 * 60 <= sec["main"] <= 46 * 60
    assert all(abs(sec[str(a)] - m * 60) <= 60 for a, m in {1: 7, 2: 7, 3: 14, 4: 9, 5: 8}.items())
```

  - 승인 확대 테스트:
    - `ap-scenes`에서 `type: table` 부품을 찾아 머리줄을 뺀 행 가운데 `r[0]`이 `O`로 시작하고 `"유지" not in r[3]`인 행을 센다.
    - `lender-value`에서 `type: tiles`의 `label == "승인 확대"` 항목을 찾아, 그 `value`가 `f"{n}개"`로 시작하는지 확인한다.
    - 부품 탐색은 `left`, `right`, `row.parts`까지 재귀로 한다.

- [ ] **Step 2: 실패를 확인한다.**
  - 실행: `pytest tests/docs/test_capstone_pitch.py -q`
  - 기대: 아직 예전 스키마라 다수 실패한다(`KeyError: 'kind'`).

- [ ] **Step 3: yaml을 새 스키마로 다시 쓴다. 이번 태스크에서는 1·2막 11장(cover\~before-after, video-intro 포함)만 쓴다.**
  - 표지(cover)
    - 카드 4개: 8개 장면, 약 2.9분, 9종, 36개
    - 카드 설명에도 실행 ID와 라벨을 넣지 않는다.
  - 몸통 유형은 설계 7장 a\~e 가운데서 고른다. 그 밖의 내용 장은 모두 요지와 가치 띠를 갖는다.
  - 노트
    - 장표 글을 읽지 않고 핵심만 짚는다. 구어체(합쇼체·해요체)로 쓰고, 앞 장을 받아 다음 장으로 넘긴다.
    - 근거 ID는 `질의응답 참고:` 줄에만 쓴다.
    - `cover` 노트에 합성 데이터 한 문장을 남긴다.

- [ ] **Step 4: 빌드와 부분 불변식을 확인한다.**
  - 실행: `python -m pitchdeck docs/deck/capstone-pitch.yaml --out $env:TEMP\pitch`
  - 실행: `pytest tests/docs/test_capstone_pitch.py -q -k "not home and not order and not console and not approval_expansion and not timing and not video_slides"`
  - 기대: 빌드 성공, 선택한 테스트 통과.

- [ ] **Step 5: 1\~11장을 렌더링해 직접 본다.**
  - `msdeck_render`로 `$env:TEMP\pitch\capstone-pitch.pptx`를 렌더링한다. 출력은 세션 files 폴더에 둔다.
  - `files\ref-1219\contact_sheet` 1\~10장과 나란히 놓고 확인한다: 넘침·겹침·잘림, 왼쪽 끝 정렬, 빈 사분면.

- [ ] **Step 6: 커밋한다.**
  - 대상: yaml과 테스트(pptx는 아직 커밋하지 않는다)
  - 메시지: `feat(deck): 피치 내용 새 스키마 이전 1부(표지~2막)와 불변식`

### Task 5: YAML 2부(3막·4막)

**Files:** Modify `docs/deck/capstone-pitch.yaml`

- [ ] **Step 1: 3막 10장과 4막 6장을 쓴다.**
  - 콘솔 화면 장(`demo`, `console-*`, `post-loan-watch`)
    - 몸통 유형 c를 쓴다: `screen` 패널 1\~2개 + `tiles` 4개.
    - 화면 파일은 `CONSOLE` 표를 그대로 따른다. `console-evidence-decision`처럼 화면이 3개인 장은 `row`로 나란히 놓는다.
  - `demo` 노트
    - "라이브 데모로 전환"을 빼고, 앞의 E2E 영상 두 편을 받아 콘솔로 이어 가는 말로 쓴다.
  - 영상 장 노트
    - 소개 한두 문장과 `영상 m:ss`만 쓴다.
  - 4막 `architecture`
    - 몸통 유형 e를 쓴다: `image: architecture-overview.png` + `box`.

- [ ] **Step 2: 빌드와 테스트를 확인한다.**
  - 실행: `python -m pitchdeck docs/deck/capstone-pitch.yaml --out $env:TEMP\pitch`
  - 실행: `pytest tests/docs/test_capstone_pitch.py -q -k "not home and not order and not approval_expansion and not timing"`
  - 기대: 빌드 성공, 선택한 테스트 통과. 이번부터 `console`과 `video_slides` 테스트가 포함된다.

- [ ] **Step 3: 12\~27장을 렌더링해 확인한다.**
  - 확인할 것: 화면 캡처 글씨를 읽을 수 있는지(패널 폭 694px 이상 권장), 타일 값이 화면 내용과 맞는지.

- [ ] **Step 4: 커밋한다.**
  - 메시지: `feat(deck): 피치 내용 2부(3막 영상·콘솔·사후 감시, 4막 기술)`

### Task 6: YAML 3부(5막·결론·부록 21장)

**Files:** Modify `docs/deck/capstone-pitch.yaml`

- [ ] **Step 1: 5막을 쓴다.**
  - `lender-value`: `tiles`에 `승인 확대 = "4개 장면"`, `숨은 위험 차단 = "3개 장면"`, `약 $1.48`, `약 2.9분`을 넣는다.
  - `poc`: 본편에서 유일하게 "합성"을 표면에 쓰는 장이다. 노트에도 쓴다.
  - `closing`
    - `values` 4개
    - `rubric`: 평가 기준 ↔ 장 번호. 내용은 예전 `ap-rubric`을 줄여서 쓴다.
    - `ask`: 파트너 금융기관 섀도 모드 파일럿 요청 한 줄
- [ ] **Step 2: 부록을 쓴다.**
  - `ap-divider` 다음에 부록 20장을 예전 내용 그대로 새 부품으로 옮긴다.
  - `ap-scenes` 표는 첫 행에 머리줄 `["장면", "셀러", "은행·세무만", "마켓 데이터 포함", "근거"]`를 두고, 그 아래 8행을 예전 값 그대로 옮긴다.
  - 부록 표면에는 출처와 라벨을 밝혀도 된다. 가치 띠 라벨은 `요점`이다.

- [ ] **Step 3: 전체 불변식과 시간을 확인한다.**
  - 실행: `python -m pitchdeck docs/deck/capstone-pitch.yaml --out $env:TEMP\pitch; pytest tests/docs -q`
  - 기대: 전부 통과한다. CLI 출력의 본편 시간은 44\~46분이어야 한다.
  - 시간 테스트가 실패하면 그 막의 노트만 늘리거나 줄인다. 장 내용은 그대로 둔다.

- [ ] **Step 4: 28\~53장을 렌더링해 확인한다.**
  - 확인할 것: 결론 장이 1219 43장과 같은 배치인지, 부록 표가 넘치지 않는지.

- [ ] **Step 5: 커밋한다.**
  - 메시지: `feat(deck): 피치 내용 3부(5막·결론·부록)`

### Task 7: 산출물 교체, 전체 QA, README

**Files:**
- Delete: `docs/deck/capstone-pitch.build.json`, `docs/deck/capstone-pitch_render/`
- Create/replace: `docs/deck/capstone-pitch.pptx`, `docs/deck/capstone-pitch.script.md`
- Modify: `README.md:75`

- [ ] **Step 1: 예전 msdeck 산출물을 지운다.**
  - 실행: `git rm -r -q docs/deck/capstone-pitch.build.json docs/deck/capstone-pitch_render`

- [ ] **Step 2: 저장소 위치에 빌드한다.**
  - 실행: `$env:PYTHONPATH='docs/deck/tools'; python -m pitchdeck docs/deck/capstone-pitch.yaml`
  - 기대: `53장 · 본편 44~46분 → docs\deck\capstone-pitch.pptx`. 대본도 함께 생긴다.

- [ ] **Step 3: 전체 시각 QA를 한다.**
  - `msdeck_render`로 53장 PNG와 contact sheet를 만들고, 1219 contact sheet와 나란히 본다. 설계 11장의 다섯 항목을 장마다 확인한다.
  - `msdeck_lint`를 pptx에 돌리고, 오버플로 경고만 본다.
  - 고친 것이 있으면 Task 4\~6의 yaml을 고치고 Step 2부터 다시 한다.

- [ ] **Step 4: README 75행을 고친다.**
  - 새 문구: `1219 청록 스타일로 다시 만든 AMALend 피치 장표(본편 32장 · 부록 21장, 총 53장)와 45분 발표 대본(말 약 37분 + 영상 4편 약 8분, 영상은 PowerPoint에서 영상 자리에 직접 삽입). 다시 만들기: \`python -m pitchdeck docs/deck/capstone-pitch.yaml\`(\`PYTHONPATH=docs/deck/tools\`)`
  - 실제 장수나 시간이 다르면 실측값으로 쓴다.

- [ ] **Step 5: 최종 검증을 한다.**
  - 실행: `pytest tests/docs -q; ruff check docs/deck/tools tests/docs; git status --short`
  - 기대: 전부 통과한다. 남은 변경은 의도한 파일뿐이다.

- [ ] **Step 6: 커밋한다.**
  - 메시지: `feat(deck): 1219 스타일 피치 장표·대본 생성, msdeck 산출물 정리`
