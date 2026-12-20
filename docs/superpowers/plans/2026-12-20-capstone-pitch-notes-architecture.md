# 피치 장표 노트 보강·아키텍처 확대 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**목표:** 표지 카드, 장 순서, 아키텍처 장을 고치고 새 장을 넣는다. 발표 노트에서 질의응답 줄을 지우고 노트를 보강해 본편을 50분 이내로 맞춘다.

**구조:**
- 내용 원본은 `docs/deck/capstone-pitch.yaml` 하나다.
- 생성기는 이미 전체 폭 그림 본문(`body: [ {type: image} ]`, value가 없으면 아래 경계 672)을 지원하므로 고치지 않는다.
- 불변식은 `tests/docs/test_capstone_pitch.py`가 고정한다.

**기술:** Python 3, PyYAML, python-pptx, pytest, ruff

**설계:** `docs/superpowers/specs/2026-12-20-capstone-pitch-notes-architecture-design.md`

## 전체 제약

- 내용 글씨는 12pt 이상이다. 이를 어기면 빌드가 `DeckBuildError`로 실패한다.
- 본편 content 장의 밀도는 200–500자다. 예외는 그림 부품 하나만 있는 장(architecture)이다.
- 본편 시간은 47–50분이고 `duration_min`은 50이다.
- 막별 목표 시간(±60초)은 다음과 같다.

  | 막 | 목표 |
  |---|---|
  | 1 | 8.5분 |
  | 2 | 5.5분 |
  | 3 | 15.5분 |
  | 4 | 12.5분 |
  | 5 | 8분 |

- 모든 노트(본편·부록)에 `질의응답 참고:`가 없어야 한다.
- 다음 기존 불변식을 유지한다.
  - "합성": 화면에서는 poc 장에만, 노트에서는 cover와 poc 장에만 쓴다.
  - 노트에 run ID를 쓰지 않는다.
  - 본편 `$`·`%` 수치는 원본에 있어야 한다.
  - 참조 라벨에 숫자를 쓰지 않는다.
- 새 순서는 본편 36장과 부록 19장으로, 총 55장이다.

## 리뷰 중점

- 순서를 바꾼 뒤 노트의 연결 문장이 끊기지 않아야 한다.
  - agents 장은 이제 영상 장(video-snackbox)으로 넘어가야 한다.
  - before-after 장은 사후 감시 다음에 앞에서 본 화면을 정리하고, 아키텍처로 넘어가야 한다.
- 질의응답 줄을 지우면서 화면 수치의 근거가 노트에서 사라지지 않아야 한다. 화면의 주요 수치는 노트 본문에서 말로 설명해야 한다.
- 아키텍처 장에서 지운 세 상자의 내용은 노트로 옮겨야 한다. 옮길 내용은 다음과 같다.
  - WAF 하나
  - VNet 안 Container Apps
  - Private Endpoint 전용
  - Durable Functions의 결정론
  - APIM 게이트웨이와 Prompt Shields
  - 관리 ID
- 새 장 표의 사실은 부록 해당 장의 문구와 일치해야 한다. 이 장이 부록에 없는 수치를 새로 만들면 안 된다.
- 부록 노트는 질의응답 줄만 지운다. 그 결과 내용이 한 문장 이하로 빈약해진 장이 없어야 한다.

---

### Task 1: 장 구성 변경 — 표지 카드, before-after 이동, 아키텍처 확대, 새 장

**파일:**
- 수정: `docs/deck/capstone-pitch.yaml`
  - cover cards[0]
  - before-after 블록 이동, act 3
  - architecture body와 value
  - `arch-advantages` 새 블록
  - 장 번호 참조 셀
- 테스트: `tests/docs/test_capstone_pitch.py`

**인터페이스:**
- 만드는 것: 새 장 id `arch-advantages`(kind content, act 4, architecture 바로 뒤)
- 표는 3열이다. 첫 행이 머리글이고, 그다음 5행이 들어간다.
- 근거 열 값은 다음과 같다.

  | 행 | 근거 |
  |---|---|
  | 1 | `부록 A1·A2` |
  | 2 | `부록 A4` |
  | 3 | `부록 A9` |
  | 4 | `부록 A14` |
  | 5 | `부록 A15` |

- [ ] **Step 1: 실패하는 테스트 작성**

  **(1) 장 순서 상수 수정**
  - `MAIN_ORDER`
    - before-after를 2막에서 빼고, 3막의 post-loan-watch 뒤에 둔다.
    - 4막은 `"architecture", "arch-advantages", "policy-engine", …` 순서다.
  - `NEW_SLIDES`에 `"arch-advantages"`를 더한다.
  - `test_deck_builds_at_12pt`의 장 수를 55로 바꾼다.

  **(2) 참조 상수 수정**
  - `TABLE_REFS`
    - summary 2막: `[("solution", "agents")]`
    - summary 3막: `[("video-snackbox", "before-after")]`
    - summary 4막: `[("architecture", "ms-tech-summary")]` (그대로)
  - `RUBRIC`의 `"A1 아키텍처·확장성"` 본편 값을 `[("architecture", "arch-advantages")]`로 바꾼다.
  - `TABLE_REFS`에 다음 5개를 더한다.

    ```python
    **{("arch-advantages", row, 2): ids_ for row, ids_ in ARCH_EVIDENCE.items()}
    ```

    - `ARCH_EVIDENCE`의 키는 각 행의 첫 칸 문구다.
    - 값은 순서대로 다음 부록 id 목록이다.
      1. `["ap-network", "ap-keyless"]`
      2. `["ap-orchestration"]`
      3. `["ap-ms-foundry"]`
      4. `["ap-cost"]`
      5. `["ap-iac"]`

  **(3) 새 테스트 추가**

  ```python
  def test_cover_first_card_is_data():
      cover = {s["id"]: s for s in load()["slides"]}["cover"]
      assert cover["cards"][0]["value"] == "4종 데이터"
      assert cover["cards"][0]["label"] == "은행·세무 + 동의 마켓·PG"

  def test_architecture_is_full_width_image():
      arch = {s["id"]: s for s in load()["slides"]}["architecture"]
      assert isinstance(arch["body"], list) and [p["type"] for p in arch["body"]] == ["image"]
      assert "value" not in arch
  ```

  **(4) 밀도 검사 예외**
  - `test_content_density`에서 body가 image 부품 하나뿐인 장을 빼도록 고친다.

- [ ] **Step 2: 실패 확인**

  실행: `python -m pytest tests/docs -q`

  예상 결과: FAIL이 나와야 한다.
  - `MAIN_ORDER`
  - 참조 테스트
  - cover
  - architecture
  - 빌드 장 수

- [ ] **Step 3: YAML 수정**

  **cover**
  - 첫 카드를 다음으로 바꾼다.
    - value: `4종 데이터`
    - label: `은행·세무 + 동의 마켓·PG`
    - desc: 한 줄 이내. 동의 범위 안에서만 읽는다는 내용

  **before-after**
  - 블록을 post-loan-watch 뒤로 옮기고 `act: 3`으로 바꾼다.

  **architecture**
  - `body:`를 `- type: image, file: architecture-overview.png` 하나로 바꾼다.
  - `value:`를 지운다.
  - 노트는 Task 2에서 보강한다.

  **arch-advantages** (architecture 뒤에 새로 넣는다)
  - 설계 문서 6절의 표를 쓴다.
    - 머리글: `["설계 선택", "기술적 장점", "근거"]`
    - widths는 구현자가 정한다.
  - value: 설계 문서의 가치 줄 메시지. label은 `기술 가치`
  - 노트: 임시로 두세 문장. Task 2에서 보강한다.

  **장 번호 참조 셀**
  - summary 표 "장" 열, why-hard "답하는 장", tech-diff "증거" 열, closing rubric where, ap-rubric 표를 새 번호로 고친다.
  - `INLINE_REFS`의 대상(A10, A16)은 부록 번호라 바뀌지 않는다.

  **summary 막별 내용 문구**
  - 2막의 "업무 변화"는 solution 장이 계속 맡으니 그대로 둔다.
  - 3막 끝에 "도입 전후 비교"를 더한다.
  - 4막에 "아키텍처 장점"을 더한다.
  - 밀도(500자 이하)를 넘지 않게 한다.

- [ ] **Step 4: 통과 확인**

  다음 명령을 실행한다.
  - `$env:PYTHONIOENCODING='utf-8'; $env:PYTHONPATH='docs/deck/tools'; python -m pytest tests/docs -q`
  - `python -m ruff check docs/deck/tools tests/docs`

  예상 결과
  - `test_timing_targets` 외에는 모두 PASS다.
  - 시간 테스트는 Task 2에서 고친다. 이 테스트가 실패하면 원인이 막별 시간뿐인지 확인한다.
  - 넘침(`DeckBuildError`)이 나면 새 장의 문구를 줄여 해결한다.

- [ ] **Step 5: 커밋**

  ```bash
  git add docs/deck/capstone-pitch.yaml tests/docs/test_capstone_pitch.py
  git commit -m "feat(deck): 표지 4종 데이터 카드, before-after 이동, 아키텍처 확대와 장점 장 추가"
  ```

### Task 2: 발표 노트 — 질의응답 줄 삭제와 보강, 50분 맞춤

**파일:**
- 수정: `docs/deck/capstone-pitch.yaml`
  - 모든 `notes`
  - `deck.duration_min: 50`
- 테스트: `tests/docs/test_capstone_pitch.py`

**인터페이스:**
- 쓰는 것: Task 1의 장 순서
- 만드는 것: 없음

- [ ] **Step 1: 실패하는 테스트 작성**

  ```python
  def test_no_qa_lines_in_notes():
      assert [s["id"] for s in load()["slides"] if QA_PREFIX in (s.get("notes") or "")] == []

  def test_architecture_notes_cover_removed_boxes():
      body = notes_body({s["id"]: s for s in load()["slides"]}["architecture"])
      assert all(k in body for k in ("WAF", "Container Apps", "Private Endpoint", "Durable Functions",
                                     "API Management", "Prompt Shields", "관리 ID"))
  ```

  기존 테스트는 다음과 같이 고친다.
  - `test_removed_slide_facts_kept`
    - 검사 대상을 질의응답 줄에서 tech-diff 장의 `notes_body`로 바꾼다.
    - 22.2%, 84.7%, $3,500이 모두 있어야 한다.
  - `test_timing_targets`
    - 본편 범위: `47 * 60 <= main <= 50 * 60`
    - 막별 목표: `{1: 8.5, 2: 5.5, 3: 15.5, 4: 12.5, 5: 8}`
  - `DECK_SETTINGS["duration_min"]`은 50이다.

- [ ] **Step 2: 실패 확인**

  실행: `python -m pytest tests/docs -q`

  예상 결과: 다음이 FAIL이어야 한다.
  - `test_no_qa_lines_in_notes`
  - `test_architecture_notes_cover_removed_boxes`
  - `test_removed_slide_facts_kept`
  - 시간·설정 테스트

- [ ] **Step 3: 노트 수정**

  **(1) 질의응답 줄 삭제**
  - 모든 장에서 `질의응답 참고:` 줄을 지운다.
  - 그 줄에 있던 사실은 다음 기준으로 처리한다.
    - 발표자가 질문을 받으면 말할 만한 것만 본문에 말로 넣는다.
    - run ID, 경로, ADR 번호, 모델 배포명은 버린다.

  **(2) 보강할 노트**

  | 장 | 보강 내용 |
  |---|---|
  | architecture | 지운 세 상자의 내용과 가치 줄의 메시지 |
  | arch-advantages | 다섯 행을 하나씩 설명하고, 기관 입장에서의 의미로 마무리 |
  | before-after | 첫 문장은 "지금까지 보신 화면을 숫자로 정리하면…" 흐름으로 쓴다. 끝 문장은 아키텍처로 넘어간다 |
  | 콘솔 장 6개 | 화면에서 어디를 가리키며 말할지 한두 문장 |
  | tech-diff | 대안 비교 수치를 한두 문장으로 설명 |

  **(3) 연결 문장**
  - agents 노트의 끝: 영상(video-snackbox)으로 넘어간다.
  - post-loan-watch 노트의 끝: before-after로 넘어간다.

  **(4) 부록 노트**
  - 질의응답 줄을 지운 뒤 한 문장 이하로 남는 장만 한두 문장 보강한다.

  **(5) 시간 맞춤**
  - 막별 목표에 들도록 다른 노트의 중복 문장을 줄인다.
  - 장별 시간은 `python -c "...slide_seconds..."`로 확인한다.

- [ ] **Step 4: 통과 확인**

  실행: `python -m pytest tests/docs -q; python -m ruff check docs/deck/tools tests/docs`

  예상 결과: 모두 PASS다.

- [ ] **Step 5: 커밋**

  ```bash
  git commit -am "feat(deck): 발표 노트의 질의응답 줄 삭제와 노트 보강, 본편 50분 이내"
  ```

### Task 3: 렌더 QA, 산출물, README

**파일:**
- 다시 만들기
  - `docs/deck/capstone-pitch.pptx`
  - `docs/deck/capstone-pitch.script.md`
- 수정: `README.md` 75행 근처의 피치 장표 행

- [ ] **Step 1: 임시 빌드와 렌더**

  1. `python -m pitchdeck docs/deck/capstone-pitch.yaml --out $env:TEMP\pitch`로 빌드한다.
  2. 그 pptx를 `msdeck_render`로 렌더한다.
  3. 다음 장을 하나씩 본다.
     - 1장(표지)
     - 2장(요약)
     - 22장(before-after)
     - 23장(아키텍처): 그림이 가로 약 930px로 커졌는지 본다.
     - 24장(새 장)
     - 30장(tech-diff)
     - 36장(closing)
  4. 넘침, 잘림, 빈 상자가 있으면 YAML을 고치고 다시 빌드한다.

- [ ] **Step 2: 저장소 빌드**

  1. PowerPoint에서 `capstone-pitch.pptx`가 열려 있으면 사용자에게 닫아 달라고 요청한다.
  2. `--out` 없이 빌드한다.
  3. script.md 머리글을 확인한다.
     - 장 수: "55장(본편 36장 · 부록 19장)"
     - 본편 예상 시간
     - 목표: 50분

- [ ] **Step 3: README 수정**

  피치 장표 행을 다음처럼 고친다.
  - 본편 36장 · 부록 19장, 총 55장
  - 약 50분 목표 발표 대본(예상 시간은 script.md 값)

- [ ] **Step 4: 테스트와 커밋**

  1. `python -m pytest tests/docs -q`가 모두 PASS인지 확인한다.
  2. 커밋한다.

     ```bash
     git add README.md docs/deck/capstone-pitch.pptx docs/deck/capstone-pitch.script.md
     git commit -m "docs(deck): 노트 보강판 장표·대본 재생성과 README 갱신"
     ```
