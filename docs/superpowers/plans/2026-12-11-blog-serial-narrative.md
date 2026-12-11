# 개발 일지 블로그 연재형 재구성 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 39편(EN/KO)을 처음 독자가 1편부터 이어 읽는 연재물로 만들고, 새 편도 같은 흐름에 자동으로 붙게 한다.

**Architecture:** `_data/parts.yml`과 `episodes.yml`의 `part` 필드로 부를 정의하고, Liquid include가 순서를 계산해 부 머리·지난 이야기·이전/다음 링크를 그린다. 본문은 부 단위로 다듬고, 사실 보존은 편집 전후 토큰 비교로 검증한다. `check_site`가 부·링크 규칙을 강제한다.

**Tech Stack:** Jekyll(minima, GitHub Pages `actions/jekyll-build-pages`), Liquid, Python 3.12(`blog/tools`, pytest, pyyaml).

**Spec:** `docs/superpowers/specs/2026-12-11-blog-serial-narrative-design.md`

## Global Constraints

- `ref`, 날짜, `permalink`, 파일 이름은 바꾸지 않는다.
- 숫자, 단위, PR 번호, 날짜, 코드·명령, 사용자 인용문, `## 오늘의 교훈`/`## Takeaway`의 주장은 한 글자도 바꾸지 않는다.
- 연결 문장은 앞 편 본문에 실제로 있는 내용만 쓴다.
- 익명성: 이름, 고객, 내부 ID, 호스트, 로컬 경로 금지.
- `## Takeaway`(en) / `## 오늘의 교훈`(ko)은 편마다 정확히 한 번.
- 새 텍스트에 `{{`·`{%`가 들어가면 `{% raw %}`…`{% endraw %}`로 감싼다.
- KO 범위 물결표는 코드 밖에서 `\~`.
- 본문 링크는 같은 언어 안 Markdown 상대 경로 `[..](../day-NN/)`.
- day-01\~18: 제목·`summary`·첫 문단·고정 소제목은 `9ae678c` 이전 대화체 원문을 바탕으로 하되 `9ae678c`가 정리한 기술 판단 요점을 유지한다(hybrid). 본문은 그대로.
- day-19\~26: KO는 "안녕하세요."로 시작. 고정 소제목이 있으면 서술형으로. 제목·`summary`는 필요할 때만 다듬는다.
- day-27\~39: 문체 그대로, 연결 문장과 링크만.
- EN은 day-27 이후 EN 편처럼 인사 없이 앞 편 연결이나 장면으로 시작하는 대화형 1인칭.
- 제목을 바꾸면 front matter `title`과 `episodes.yml`의 `title_en`/`title_ko`를 함께 고친다.
- 파일은 LF, UTF-8(BOM 없음).
- 검사 세 개가 exit 0: `python -m blog.tools.scan_sensitive --denylist <비공개 denylist> blog`, `python -m blog.tools.check_site blog`, `python -m pytest -q -p no:cacheprovider blog/tools/tests`.

## Review Focus

1. 첫 편(day-01)에는 "지난 이야기"가 없고, 마지막 편에는 "다음 편은 준비 중입니다"/"Next episode in progress"가 나와야 한다. 새 편이 붙으면 이전 마지막 편에 자동으로 다음 링크가 생긴다.
2. `summary`에 따옴표·`<`·`&`가 있어도 "지난 이야기" 상자가 깨지지 않는다(`escape`).
3. 부가 바뀌는 경계(day-05→06 등)에서도 연결 문장이 앞 편과 이어진다. 부 머리 줄의 편 순번은 전체 순번이다.
4. 본문 상대 링크 `../day-NN/`가 baseurl `/ms-ama-04` 아래에서 같은 언어 편으로 간다. 존재하지 않는 `ref`를 가리키면 `check_site`가 실패한다.
5. 편집으로 숫자·PR 번호·인용이 사라지지 않는다(사실 보존 비교, Task 3에서 만든 도구).

---

### Task 1: 부 데이터와 `check_site` 규칙

**Files:**
- Create: `blog/_data/parts.yml`
- Modify: `blog/_data/episodes.yml` (모든 항목에 `part`)
- Modify: `blog/tools/check_site.py`
- Test: `blog/tools/tests/test_check_site.py`

**Interfaces:**
- Produces: `parts.yml` 항목 `{id: int, title_en, title_ko, intro_en, intro_ko}`; `episodes.yml` 항목에 `part: <int>`.
- 부 구분: 1=day-01\~05, 2=day-06\~11, 3=day-12\~20, 4=day-21\~26, 5=day-27\~32, 6=day-33\~39. KO 가제: 1 "출발: 과제를 읽고 방향을 잡다", 2 "여러 시도에서 하나로", 3 "데이터와 심사를 단단하게", 4 "USD 전환과 동의 삭제", 5 "에이전트다움을 묻다", 6 "운영의 빈틈을 메우다". EN 제목과 소개(2\~3문장, EN/KO)는 해당 편들의 `summary`와 본문만 근거로 쓴다.

- [ ] **Step 1: 실패하는 테스트 작성** — `test_check_site.py`에 아래 케이스 추가(기존 픽스처 작성 방식을 따른다):
  - `test_episode_without_part_fails`: `part` 없는 항목 → 문제 목록에 `day-01: missing part` 포함.
  - `test_unknown_part_fails`: `part: 9`가 `parts.yml`에 없음 → `day-01: unknown part 9`.
  - `test_part_missing_text_fails`: 부에 `intro_ko` 없음 → `parts.yml: part 1 missing intro_ko`.
  - `test_parts_must_be_contiguous`: 순서가 1,2,1 → `part 1 is not contiguous in episodes.yml`.
  - `test_body_link_to_unknown_ref_fails`: 본문 `[x](../day-99/)` → `<rel>: link to unknown ref day-99`.
  - `test_body_link_to_known_ref_passes`: `[x](../day-01/)` → 해당 문제 없음.
  - `test_missing_parts_file_fails`: `parts.yml` 없음 → `_data/parts.yml: missing`.
- [ ] **Step 2: 실행해 실패 확인** — `python -m pytest -q -p no:cacheprovider blog/tools/tests/test_check_site.py` → 새 테스트 FAIL.
- [ ] **Step 3: `check_site.py` 구현** — `_load_parts(root, problems) -> dict[int, dict]`를 더하고, `_load_episodes`가 `part`를 검사하도록, `_check_post`가 본문에서 `\]\(\.\./(day-\d+)/\)`를 찾아 알려진 `ref`인지 검사하도록 한다. 메시지는 Step 1 문자열 그대로.
- [ ] **Step 4: 데이터 작성** — `parts.yml` 6개 부, `episodes.yml` 39개 항목에 `part`.
- [ ] **Step 5: 검사 실행** — 세 검사 exit 0.
- [ ] **Step 6: Commit** — `blog: 부 데이터와 check_site 부·링크 검사`

### Task 2: 길잡이 레이아웃, 목록, PR 빌드

**Files:**
- Create: `blog/_includes/series-nav.html`
- Modify: `blog/_layouts/post.html`, `blog/index.md`, `blog/en/index.md`, `blog/ko/index.md`, `blog/assets/main.scss`
- Modify: `.github/workflows/blog-pages.yml`

**Interfaces:**
- Consumes: Task 1의 `site.data.parts`, `episodes[].part`.
- Produces: `{% include series-nav.html position="top" %}` / `position="bottom"`.

- [ ] **Step 1: `series-nav.html` 작성** — `site.data.episodes`에서 `page.ref`의 위치(전체 순번 n, 1부터)를 찾고, 같은 언어의 이전/다음 글을 `site.posts`에서 `ref`+`lang`으로 찾는다.
  - top: KO `제{part}부 · {부 제목} · {n}편`, EN `Part {part} · {title} · Episode {n}`. 그 아래 이전 편이 있으면 KO `지난 이야기:` / EN `Previously:` + 이전 편 제목 링크 + ` — ` + 이전 편 `summary | escape`.
  - bottom: `← 이전 편: {제목}` / `다음 편: {제목} →`(EN `← Previous: {title}` / `Next: {title} →`). 다음 편이 없으면 KO `다음 편은 준비 중입니다`, EN `Next episode in progress`.
- [ ] **Step 2: `post.html`** — 머리 `lang-switch` 아래에 top, `</div>`(본문) 뒤에 bottom.
- [ ] **Step 3: 목록** — `en/index.md`·`ko/index.md`는 `reversed`를 빼 오래된 순으로, 부가 바뀔 때 `<h2>` 부 제목과 소개 문단을 넣는다. 맨 위에 `1편부터 읽기`/`Start from episode 1`(첫 편)과 `최신 편`/`Latest episode`(마지막 편) 링크. `index.md`의 timeline도 오래된 순 + 부 제목, 두 링크를 소개 아래에 둔다.
- [ ] **Step 4: CSS** — `.series-head`, `.series-prev`(옅은 배경 상자), `.series-nav`(양끝 정렬)만 추가.
- [ ] **Step 5: 워크플로** — `on.pull_request`(같은 `paths`)를 더하고 `deploy` 잡에 `if: github.event_name != 'pull_request'`. 새 액션은 추가하지 않는다(`tests/ci/test_supply_chain.py` 통과 유지).
- [ ] **Step 6: 검사** — 세 검사와 `python -m pytest -q -p no:cacheprovider tests/ci` exit 0.
- [ ] **Step 7: Commit 후 push, draft PR** — `blog: 연재 길잡이(부·지난 이야기·이전/다음)와 PR 빌드`. 기능 브랜치를 push하고 draft PR을 열어 `Blog Pages` build 잡이 성공하는지 확인한다. 실패하면 로그로 고친다.

### Task 3: 사실 보존 비교 도구와 1부(day-01\~05) 다듬기 — 샘플 승인 지점

**Files:**
- Create(저장소 밖, 커밋 안 함): 사실 보존 비교 스크립트(경로는 작업 지시 때 전달)
- Modify: day-01\~05 EN/KO 10개 파일, `blog/_data/episodes.yml`(제목을 바꾼 경우)

**Interfaces:**
- Produces: `python <script> <BASE> <file>...` → 파일마다 `removed:`(BASE에 있었는데 사라진 토큰)와 `added:` 목록. `removed`가 비어 있지 않으면 exit 1.
- 토큰: 숫자(`[$₩]?\d[\d,]*(\.\d+)?%?`, 단위 포함 그대로), `PR \d+`, `#\d+`, `>`로 시작하는 줄, 인라인 코드 스팬, 펜스 코드 블록, `## 오늘의 교훈`/`## Takeaway` 절 전체. front matter `summary`도 포함하되 BASE `summary`에서 사라진 숫자만 `removed`로 본다.

- [ ] **Step 1: 스크립트 작성과 자기 확인** — 숫자 하나를 지운 임시 사본으로 `removed`가 나오고 exit 1인지 확인.
- [ ] **Step 2: 원문 확보** — 파일마다 `git show 9ae678c~1:<path>`(이전 대화체 원문)와 현재 파일을 나란히 읽는다.
- [ ] **Step 3: 다듬기** — Global Constraints의 day-01\~18 규칙대로 제목·`summary`·첫 문단·고정 소제목을 바꾸고, 첫 문단에 앞 편 연결 문장을 넣는다. day-01은 연재 전체를 여는 1\~2문장. 이어지는 줄기는 앞 편으로 링크.
- [ ] **Step 4: 사실 보존 비교** — `BASE=origin/main`으로 10개 파일 → `removed` 없음. `added`는 연결 문장에서 온 것인지 보고서에 적는다.
- [ ] **Step 5: 검사** — 세 검사 exit 0.
- [ ] **Step 6: Commit 후 push** — `blog: 1부(day-01~05) 연재 문체와 연결`.
- [ ] **Step 7: 멈추고 사용자 승인** — 컨트롤러가 사용자에게 1부 KO/EN을 보여 주고 문체 승인을 받는다. 수정 요청은 이 Task에서 반영한 뒤 다음 Task로 간다.

### Task 4: 2부(day-06\~11) 다듬기

**Files:** day-06\~11 EN/KO 12개 파일, 필요 시 `episodes.yml`

- [ ] **Step 1:** Task 3 Step 2\~3과 같은 방식(승인된 1부 문체를 기준으로). day-06 첫 문단은 day-05에서 이어진다.
- [ ] **Step 2:** 사실 보존 비교 `removed` 없음.
- [ ] **Step 3:** 세 검사 exit 0.
- [ ] **Step 4: Commit** — `blog: 2부(day-06~11) 연재 문체와 연결`.

### Task 5: 3부(day-12\~20) 다듬기

**Files:** day-12\~20 EN/KO 18개 파일, 필요 시 `episodes.yml`

- [ ] **Step 1:** day-12\~18은 Task 3 방식. day-19\~20은 Global Constraints의 day-19\~26 규칙.
- [ ] **Step 2:** 사실 보존 비교 `removed` 없음.
- [ ] **Step 3:** 세 검사 exit 0.
- [ ] **Step 4: Commit** — `blog: 3부(day-12~20) 연재 문체와 연결`.

### Task 6: 4부(day-21\~26) 다듬기

**Files:** day-21\~26 EN/KO 12개 파일, 필요 시 `episodes.yml`

- [ ] **Step 1:** day-19\~26 규칙. 동의 삭제 줄기(day-21)와 USD 전환 줄기(day-21\~26)의 연결을 본문에 드러낸다.
- [ ] **Step 2:** 사실 보존 비교 `removed` 없음.
- [ ] **Step 3:** 세 검사 exit 0.
- [ ] **Step 4: Commit** — `blog: 4부(day-21~26) 연재 문체와 연결`.

### Task 7: 5\~6부(day-27\~39) 연결 문장과 거슬러 링크

**Files:** day-27\~39 EN/KO 26개 파일

- [ ] **Step 1:** 문체는 그대로. 첫 문단에 앞 편 연결 1\~2문장(이미 있으면 다듬기만). 최소 줄기 링크: 동의 삭제 day-31→21, day-39→21·31; USD 후속 day-27·28→26; 측정·예산 day-25→08, day-36→25, day-37→36; 리뷰 day-33→16, day-35→33, day-38→35. 링크를 거는 편이 Task 7 범위 밖(day-25)이면 이 Task에서 함께 고친다.
- [ ] **Step 2:** 사실 보존 비교 `removed` 없음.
- [ ] **Step 3:** 세 검사 exit 0.
- [ ] **Step 4: Commit** — `blog: 5~6부(day-27~39) 연결 문장과 줄기 링크`.

### Task 8: 유지 규칙 문서화와 마무리

**Files:** `blog/README.md`

- [ ] **Step 1:** "Update workflow"에 새 편 규칙 추가: `episodes.yml`에 `part`(새 부는 `parts.yml`), 첫 문단은 앞 편에서 이어지게, 이어지는 줄기는 `../day-NN/`로 링크, 문체는 KO "안녕하세요 + 블로그체"/EN 대응 대화형. "Post front matter"와 "Layout"에 `parts.yml`, `series-nav.html` 반영. "Checks"에 새 `check_site` 규칙 한 줄.
- [ ] **Step 2:** 세 검사 exit 0, draft PR의 `Blog Pages` build 성공.
- [ ] **Step 3: Commit 후 push** — `docs(blog): 연재 규칙과 구조 반영`. PR을 ready로 바꾸고 머지는 사용자 승인 뒤.
