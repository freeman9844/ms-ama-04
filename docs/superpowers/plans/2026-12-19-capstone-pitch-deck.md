# AMALend 피치 장표 재구성 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 현행 40장 권고안 장표를 "AMALend가 대출 기관에 파는 피치" 흐름(5막 + 부록)의 msdeck 스펙 `docs/deck/capstone-pitch.yaml`로 새로 쓰고, PPTX·발표 노트(45분)를 빌드한다.

**Architecture:** 먼저 스펙 검사 테스트(`tests/docs/test_capstone_pitch.py`)를 쓰고 덱 설정·표지를 만든다. 그다음 막 단위로 장을 더해 가며 매번 전체 덱을 빌드하고, 그 막의 장만 lint·render로 확인한다. 마지막 과제에서 발표 시간, 대응표, 시각 검토를 마무리하고 산출물을 커밋한다. 기존 장표 파일은 건드리지 않는다.

**Tech Stack:** msdeck MCP(`msdeck_build`·`msdeck_lint`·`msdeck_render`·`msdeck_script`·`msdeck_icons`·`msdeck_schema`), YAML, Python 3.12 + pytest + PyYAML, python-pptx(원본 추출·수치 검사용, 로컬에만 있음).

**Spec:** `docs/superpowers/specs/2026-12-19-capstone-pitch-deck-design.md`

## Global Constraints

- 스펙 YAML을 쓰기 전에 `msdeck` 스킬을 불러 그 지침을 따른다. 블록 필드는 `msdeck_schema`로 확인한다. 애니메이션·전환 효과는 넣지 않는다.
- 산출물: `docs/deck/capstone-pitch.yaml` → `docs/deck/capstone-pitch.pptx`, `docs/deck/capstone-pitch.script.md`, `docs/deck/capstone-pitch.build.json`, `docs/deck/capstone-pitch_render/`. 기존 `capstone.pptx`, `capstone-1215.pptx`, `capstone - 1207.pptx`, `capstone.en.pptx`, `capstone.script.md`, `capstone.build.json`은 수정·삭제하지 않는다.
- 덱 설정(정확히): `title: "AMALend — 마켓 셀러 대출을 여는 에이전틱 심사 플랫폼"`, `theme: light`, `level: L300`, `story: pitch`, `duration_min: 45`, `lang: ko`, `brand: microsoft`, `script: full`, `footer: "AMALend · AMA Capstone"`, `company: "[회사]"`, `job_title: "[직책]"`, `presenter: "[발표자 이름]"`, `date: "2026년 12월"`, `output: capstone-pitch.pptx`, `audience: "대출 기관 의사결정자·기술 검토자 시선의 캡스톤 심사위원"`. 템플릿은 기본값(edge)을 쓴다.
- 내용 근거는 `docs/deck/capstone-1215.pptx` 장 문구와 `docs/deck/capstone.script.md`뿐이다. 둘이 어긋나면 1215본 장 문구를 따른다. 새 수치를 만들거나 측정하지 않은 결과를 단정하지 않는다.
- 쓸 수 있는 핵심 수치와 꼬리표: 자동 구간 p95 약 2.9분(검증 환경 측정) · AI 약 $0.28/건 · 월 1,000건 기준 기술비 약 $1.48/건(계산값) · 수작업 $3,500/건(문헌 가정, $6,000 대출 기준) · 기존 약 2주 → 목표 48시간 · 어려운 적요 분류율 84.7%(규칙만 22.2%) · 마켓 데이터가 판정을 바꾼 장면 8개(기회 5, 위험 3) · 조기경보 평균 67.9일 선행(14\~89일) · 에이전트 단계 성공률 89.5%·100%·98.97% · Bicep 36개 · 에이전트 9종.
- "합성"이라는 말은 본편 장표 표면에서 `poc` 장에만, 본편 발표 노트에서는 `cover`와 `poc` 장에만 쓴다. 부록 장은 출처를 밝혀도 된다.
  - `cover` 노트 문장(그대로): "오늘 보여 드리는 수치는 검증 환경의 합성 셀러 시나리오에서 얻은 것입니다."
  - `poc` 장 문장(그대로): "실제 고객 데이터 없이, 합성 셀러 시나리오로 마켓 데이터가 판정을 바꾸거나 지키는 장면을 재현해 가치가 작동함을 증명했습니다."
- run ID(`load-…`, `job-eval-…`), 커밋 해시, `n=` 표기는 본편 장표 표면과 노트 본문에 쓰지 않는다. 필요하면 노트 맨 끝 줄 `질의응답 참고: …`에만 둔다.
- 본편에서 "결재", "CBO·CRO께" 같은 내부 권고안 표현과 "아직 측정 안 함" 고백을 쓰지 않는다. 미확인 항목은 "파일럿에서 확인할 지표"로 말한다. 한계는 `adoption`과 부록(`ap-quality`, `ap-cost`)에 정직하게 남긴다.
- 고객 호칭은 "대출 기관" 또는 "파트너 금융기관". 제공 방식은 "대출 기관의 Azure 구독에 Bicep으로 설치, 셀러 데이터·심사역 결정·대출 장부는 기관 소유". 마지막 요청은 "파트너 금융기관으로 섀도 모드 파일럿에 참여해 통과 지표를 함께 정해 달라"로 `summary`·`adoption`·`closing`·마지막 노트를 맞춘다.
- 장 제목은 대출 기관이 얻는 것을 말하는 주장형 한 문장. 노트는 구어체 한국어 피치 화법(공감 → 해법 → 증거 → 다음 장 연결). 제품명·Azure 서비스명은 영문 그대로.
- 부록 장은 모두 `optional: true`이고 id가 `ap-`로 시작한다. 부록 노트는 질의응답용 요지만 짧게 쓴다.
- 본편(부록 섹션 장 앞까지) 발표 시간 합계는 43\~45분. 막별 목표: 표지·요약·1막 약 7분, 2막 약 8분, 3막 약 11분(콘솔 장당 약 1분, 라이브 데모 2분 포함), 4막 약 10분, 5막 약 7분.
- 원본 문구 추출본(커밋하지 않음): `C:\Users\jungwoonlee\.copilot\session-state\1c1ff04f-5e96-4354-9214-5507c75e1267\files\capstone-1215-outline.md`. 장 내용을 옮길 때는 이 파일과 `docs/deck/capstone.script.md`의 같은 장 번호를 읽는다.
- Markdown에서는 범위 물결표를 `\~`, 표 안의 `|`를 `\|`로 이스케이프한다.
- 커밋 트레일러: `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`, `Copilot-Session: 1c1ff04f-5e96-4354-9214-5507c75e1267`. push는 하지 않는다(사용자가 정한다).

### 장 id와 순서(모든 과제가 이 id를 쓴다)

괄호는 현행 1215본 장 번호. ★는 새 장.

| 막 | id(순서대로) |
|---|---|
| 표지 | `cover`(1) · `summary`(2) |
| 1막 문제·기회 | `sec-problem` · `market-gap`(4) · `why-hard`(5) · `why-now`★ |
| 2막 해법 | `sec-solution` · `solution`(3) · `why-amalend`(6) · `journey`(8) · `agents`(9) · `before-after`(10) |
| 3막 실제로 돈다 | `sec-demo` · `demo`(11) · `console-cashflow`(12) · `console-marketplace`(13) · `console-policy`(14) · `console-opinion`(15) · `console-evidence-decision`(16) · `post-loan-watch`(17) |
| 4막 기술 가치 | `sec-tech` · `architecture`(18) · `policy-engine`(28) · `grounded-opinion`(29) · `post-loan-monitoring`(30) · `responsible-ai`(31) · `ms-tech-summary`★(24\~26·35·39 요약) |
| 5막 비즈 가치 | `sec-value` · `lender-value`★(4·10·34) · `poc`★(27 요약) · `three-parties`(37) · `adoption`(38) · `closing`(40) |
| 부록 | `sec-appendix`(layout section, title "부록") · `ap-principles`(7) · `ap-network`(19) · `ap-keyless`(20) · `ap-components`(21) · `ap-orchestration`(22) · `ap-consent`(23) · `ap-ms-compute`(24) · `ap-ms-data`(25) · `ap-ms-foundry`(26) · `ap-scenes`(27) · `ap-dev-process`(32) · `ap-quality`(33) · `ap-cost`(34) · `ap-iac`(35) · `ap-ops`(36) · `ap-section-d`(39) · `ap-rubric`★(2·40의 대응 내용) |

`sec-*` 장은 `layout: section`이다. 4막이 시간을 넘으면 `post-loan-monitoring`을 부록으로 옮길 수 있다(id를 `ap-post-loan-monitoring`으로 바꾸고 테스트의 `COVERAGE[30]`도 함께 바꾼다). 데모·콘솔 장은 줄이지 않는다.

### 콘솔 화면 배치(현행 1215본에서 확인한 대로)

| id | 이미지(`docs/deck/assets/`) |
|---|---|
| `demo` | `console-application-summary.png` |
| `console-cashflow` | `console-tab-cashflow-capacity.png`, `console-tab-cashflow-monthly.png` |
| `console-marketplace` | `console-tab-marketplace.png`, `console-tab-settlement.png` |
| `console-policy` | `console-tab-policy.png` |
| `console-opinion` | `console-tab-opinion.png`, `console-tab-reflection.png` |
| `console-evidence-decision` | `console-tab-evidence.png`, `console-tab-consent.png`, `console-tab-decision.png` |
| `post-loan-watch` | `console-loan-watch.png` |
| `ap-ops` | `console-system-health-flow.png` |
| `architecture` | `architecture-overview.png`(Task 1에서 1215본 18장 그림을 추출) |

## Review Focus

- **숨은 합성 단서:** 부제·`cite`·`caption`·표 셀·카드 본문 어디에든 "합성"이 남으면 반목표 위반이다. 블록 안까지 재귀로 모은 표면 문자열로 검사한다 → Task 1 `test_synthetic_mentioned_only_on_poc`.
- **근거 없는 수치:** 피치 톤으로 다듬다가 `$`·`%` 수치가 원본에 없는 값으로 바뀌거나 새로 생기는 경우. 본편 표면의 `$`·`%` 수치는 모두 1215본 장 문구나 `capstone.script.md`에 있어야 한다 → Task 1 `test_main_figures_come_from_sources`.
- **콘솔 화면이 안 읽힘:** 두세 장 화면을 한 장에 넣으면 글씨가 읽히지 않는다. 장당 화면이 차지하는 폭과 글씨를 render PNG로 확인한다 → Task 3 Step 4(시각 확인), 배치는 Task 1 `test_console_screens_placed`.
- **본편에 남은 run ID·n수:** 수치 꼬리표를 옮기다 노트 본문에 `load-…`, 해시, `n=48`이 섞이는 경우 → Task 1 `test_no_run_ids_in_main`.
- **내용 누락:** 막을 다시 짜다 현행 장 하나가 어디에도 대응되지 않는 경우 → Task 1 `test_every_source_slide_has_a_home`(Task 6에서 통과).

---

### Task 1: 검사 테스트, 원본 추출, 덱 설정과 표지·요약

**Files:**
- Create: `tests/docs/test_capstone_pitch.py`
- Create: `docs/deck/capstone-pitch.yaml`와 빌드 산출물(`.pptx`·`.script.md`·`.build.json`·`_render/`). 이후 과제도 `docs/deck/capstone-pitch*`로 산출물을 함께 커밋한다.
- Create: `docs/deck/assets/architecture-overview.png`
- Modify: `README.md:74`(발표 장표 행)
- 생성(커밋 안 함): 원본 추출본(Global Constraints의 경로)

**Interfaces:**
- Produces: 테스트 모듈 상수 `COVERAGE: dict[int, str]`(현행 장 번호 → 새 id), `NEW_SLIDES: set[str]`, `CONSOLE: dict[str, list[str]]`. 함수 `load() -> dict`, `split(slides) -> tuple[list, list]`(본편, 부록), `surface(obj) -> list[str]`, `notes_body(slide) -> str`. 이후 과제는 이 테스트 파일로 검증만 하고, 위 "장 id와 순서" 표의 id로 장을 추가한다.

- [ ] **Step 1: 원본 추출**

python-pptx로 `docs/deck/capstone-1215.pptx`의 장마다 `## N` 제목 아래 모든 텍스트 프레임·표 셀 문구와 발표 노트를 UTF-8로 추출본 경로에 쓴다. 18장의 그림(1280×720 PNG)은 `docs/deck/assets/architecture-overview.png`로 저장한다. 확인: 추출본에 `## 1`\~`## 40`이 있고 한글이 깨지지 않는다(PowerShell 콘솔 출력은 깨질 수 있으니 파일로 쓴다).

- [ ] **Step 2: 실패하는 테스트 작성** — `tests/docs/test_capstone_pitch.py`

```python
"""AMALend 피치 장표 스펙 검사: 덱 설정, 현행 40장 대응, 합성·run ID 노출, 콘솔 화면, 수치 출처."""
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
DECK = ROOT / "docs" / "deck"
SPEC = DECK / "capstone-pitch.yaml"
COVERAGE = {
    1: "cover", 2: "summary", 3: "solution", 4: "market-gap", 5: "why-hard", 6: "why-amalend",
    7: "ap-principles", 8: "journey", 9: "agents", 10: "before-after", 11: "demo",
    12: "console-cashflow", 13: "console-marketplace", 14: "console-policy", 15: "console-opinion",
    16: "console-evidence-decision", 17: "post-loan-watch", 18: "architecture", 19: "ap-network",
    20: "ap-keyless", 21: "ap-components", 22: "ap-orchestration", 23: "ap-consent",
    24: "ap-ms-compute", 25: "ap-ms-data", 26: "ap-ms-foundry", 27: "ap-scenes",
    28: "policy-engine", 29: "grounded-opinion", 30: "post-loan-monitoring", 31: "responsible-ai",
    32: "ap-dev-process", 33: "ap-quality", 34: "ap-cost", 35: "ap-iac", 36: "ap-ops",
    37: "three-parties", 38: "adoption", 39: "ap-section-d", 40: "closing",
}
NEW_SLIDES = {"why-now", "ms-tech-summary", "lender-value", "poc", "ap-rubric"}
CONSOLE = {  # 계획서 "콘솔 화면 배치" 표와 같다
    "demo": ["console-application-summary.png"],
    "console-cashflow": ["console-tab-cashflow-capacity.png", "console-tab-cashflow-monthly.png"],
    "console-marketplace": ["console-tab-marketplace.png", "console-tab-settlement.png"],
    "console-policy": ["console-tab-policy.png"],
    "console-opinion": ["console-tab-opinion.png", "console-tab-reflection.png"],
    "console-evidence-decision": ["console-tab-evidence.png", "console-tab-consent.png", "console-tab-decision.png"],
    "post-loan-watch": ["console-loan-watch.png"],
    "ap-ops": ["console-system-health-flow.png"],
}
NON_SURFACE = {"notes", "source", "id", "layout", "archetype", "beat", "covers", "optional", "hidden", "skip", "grid", "theme"}
QA_PREFIX = "질의응답 참고:"
RUN_ID = re.compile(r"load-\d|job-eval-|\bn\s*=\s*\d|\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b")
FIGURE = re.compile(r"\$[\d,]+(?:\.\d+)?|\d+(?:\.\d+)?%")
```

이어서 같은 파일에 아래를 구현한다.
- `load()`: `SPEC`를 UTF-8 `yaml.safe_load`.
- `split(slides)`: `layout == "section"`이고 `title == "부록"`인 장을 기준으로 (앞 장들, 뒤 장들)을 돌려준다. 그 장이 없으면 (전체, []).
- `surface(obj)`: dict·list를 재귀로 돌며 키가 `NON_SURFACE`가 아닌 곳의 문자열을 모두 모은다.
- `notes_body(slide)`: `notes`(문자열이거나 문단 리스트)에서 `QA_PREFIX`로 시작하는 줄을 뺀 본문.

테스트와 단언:

| 테스트 | 단언 |
|---|---|
| `test_deck_settings` | `deck`이 Global Constraints의 덱 설정 값을 모두 가진다(`title`·`theme`·`level`·`story`·`duration_min`·`lang`·`brand`·`script`·`footer`·`output`), `footer`와 `title`에 "합성"이 없다 |
| `test_ids_unique` | 모든 장에 `id`가 있고 중복이 없다 |
| `test_every_source_slide_has_a_home` | `set(COVERAGE) == set(range(1, 41))`, `(set(COVERAGE.values()) \| NEW_SLIDES) - ids == set()` |
| `test_appendix_is_optional` | 부록 장은 모두 `optional is True`이고 id가 `ap-`로 시작한다. 본편 장 id는 `ap-`로 시작하지 않는다 |
| `test_synthetic_mentioned_only_on_poc` | 본편에서 표면 문자열에 "합성"이 있는 장 id 목록 ⊆ `["poc"]`. 본편에서 `notes_body`에 "합성"이 있는 장 id 집합 ⊆ `{"cover", "poc"}`. 해당 장이 이미 있으면(Task 5 이후) `poc` 표면과 `cover`·`poc` 노트에 반드시 있다 |
| `test_no_run_ids_in_main` | 본편 장의 표면 문자열과 `notes_body`에 `RUN_ID` 매치가 없다 |
| `test_no_internal_approval_tone` | 본편 표면에 "결재"가 없고, 본편 노트에 "CBO·CRO께"가 없다 |
| `test_console_screens_placed` | `CONSOLE`의 각 id가 덱에 있으면 그 장 표면 문자열 중 하나가 각 파일명으로 끝난다. `CONSOLE`의 파일 집합 == `DECK/"assets"`의 `console-*.png` 이름 집합 |
| `test_main_figures_come_from_sources` | `pytest.importorskip("pptx")`. 1215본 전 장 텍스트 + `capstone.script.md`를 합친 원문에서 공백·쉼표를 지운 문자열에, 본편 표면의 `FIGURE` 매치(같은 방식으로 정규화)가 모두 들어 있다 |

장이 아직 없는 경우(예: `poc` 미작성)에는 그 장에 대한 "반드시 있다" 단언만 건너뛴다. 나머지 단언은 그대로 둔다.

- [ ] **Step 3: 실패 확인**

Run: `python -m pytest tests/docs/test_capstone_pitch.py -q -p no:warnings`
Expected: 모든 테스트가 `FileNotFoundError`(스펙 없음)로 FAIL. `CONSOLE` 파일 집합 검사도 스펙 로드 전에 실패한다.

- [ ] **Step 4: 스펙 뼈대 작성** — `docs/deck/capstone-pitch.yaml`

`deck:` 블록은 Global Constraints 값 그대로. 장은 `cover`·`summary` 두 개만 쓴다.
- `cover`(layout title): 제목 "AMALend", 부제는 한 줄 가치 제안("재무제표 없는 마켓 셀러에게, 대출 기관이 안심하고 빌려줄 수 있게"를 다듬어도 됨). 노트에 Global Constraints의 `cover` 문장을 넣는다. 현행 1장의 합성 배너 문구는 옮기지 않는다.
- `summary`: 문제·해법·증거·요청 네 칸. 증거는 핵심 수치 2\~3개만, 요청은 섀도 모드 파일럿 참여. beat `what`.

- [ ] **Step 5: 빌드와 테스트**

`msdeck_build(spec_path=<저장소>\docs\deck\capstone-pitch.yaml)`를 실행하고 lint 오류·경고를 고친다. `contact_sheet.png`에서 표지·요약이 읽히는지 본다.
Run: `python -m pytest tests/docs/test_capstone_pitch.py -q -p no:warnings`
Expected: `test_every_source_slide_has_a_home`만 FAIL(id 누락), 나머지 PASS.

- [ ] **Step 6: README 연결**

`README.md:74` 행 아래에 새 행을 넣는다: `| [피치 장표](docs/deck/capstone-pitch.pptx) · [대본](docs/deck/capstone-pitch.script.md) | AMALend 스타트업 피치 흐름(5막 + 부록)으로 재구성한 발표 장표와 45분 발표 노트 |`. 장수는 Task 7에서 채운다.
Run: `python -m pytest tests/docs -q -p no:warnings`
Expected: `test_capstone_pitch.py::test_every_source_slide_has_a_home` 외 모두 PASS.

- [ ] **Step 7: 커밋**

```bash
git add tests/docs/test_capstone_pitch.py docs/deck/capstone-pitch* docs/deck/assets/architecture-overview.png README.md
git commit -m "feat(deck): AMALend 피치 장표 스펙 뼈대와 검사 테스트"
```

---

### Task 2: 1막 문제·기회와 2막 해법

**Files:** Modify `docs/deck/capstone-pitch.yaml`(`summary` 뒤에 추가)

**Interfaces:** Consumes: Task 1의 테스트와 id 표. Produces: `sec-problem`, `market-gap`, `why-hard`, `why-now`, `sec-solution`, `solution`, `why-amalend`, `journey`, `agents`, `before-after`.

- [ ] **Step 1: 장 작성**

추출본·`capstone.script.md`의 4·5·3·6·8·9·10장 내용을 피치 톤으로 옮긴다. 정해진 것:
- `market-gap`(beat problem), `why-hard`(problem: 데이터·통제·속도·원가 네 가지).
- `why-now`(beat why): 세 가지가 동시에 갖춰졌다 — 마켓·PG 정산·평점·반품 기록을 동의 기반으로 받을 수 있음 / 에이전트가 비정형 적요 분류·근거 의견을 분 단위로 함 / 결정적 정책·사설망·관리 ID·IaC로 금융 수준 통제를 클라우드에서 바로 갖춤. 현행 3·4·5·26장의 사실만 쓴다.
- `solution`(what): 4종 데이터로 심사.
- `why-amalend`(choose): 현행 6장의 A 수작업·B 규칙 스코어카드·C 외부 핀테크 제휴·D AMALend를 "대출 기관이 고를 수 있는 길"로 비교. C와 D의 차이는 "C는 고객·데이터·신용 판단을 밖으로 넘기고, AMALend는 기관 구독 안에 설치되어 데이터·결정·규칙 버전을 기관이 소유한다". "D가 B보다 나은지 아직 모른다"는 쓰지 않는다.
- `journey`·`agents`(how), `before-after`(change).
- 노트는 막 합계 약 15분(표지·요약 포함 1막 약 7분, 2막 약 8분)에 맞춘다.

- [ ] **Step 2: 빌드·lint**

`msdeck_build`(전체) 후 `msdeck_lint(target=<pptx>, slides=<이 막 장 번호>)`의 오류·경고를 고친다. render PNG에서 장마다 메시지 하나, 글씨 크기가 적당한지 본다.

- [ ] **Step 3: 테스트**

Run: `python -m pytest tests/docs/test_capstone_pitch.py -q -p no:warnings`
Expected: `test_every_source_slide_has_a_home`만 FAIL.

- [ ] **Step 4: 커밋**

```bash
git add docs/deck/capstone-pitch*
git commit -m "feat(deck): 피치 장표 1막 문제·기회와 2막 해법"
```

---

### Task 3: 3막 데모·콘솔·사후 감시

**Files:** Modify `docs/deck/capstone-pitch.yaml`

**Interfaces:** Consumes: "콘솔 화면 배치" 표. Produces: `sec-demo`, `demo`, `console-cashflow`, `console-marketplace`, `console-policy`, `console-opinion`, `console-evidence-decision`, `post-loan-watch`.

- [ ] **Step 1: 장 작성**

현행 11\~17장의 문구·노트를 옮긴다. 화면 장은 `shot` 블록(화면 + 핵심 메시지 + 번호 포인트)을 기본으로 쓰고, 화면이 2\~3개인 장은 `image_grid` 등으로 나눠도 된다. 이미지 경로는 표 그대로. beat는 `feature`(`demo`는 `proof`도 가능). 라이브 데모 2분을 포함해 막 합계 약 11분.

- [ ] **Step 2: 빌드·lint**

`msdeck_build` 후 이 막 장만 `msdeck_lint`. 경고를 고친다.

- [ ] **Step 3: 테스트**

Run: `python -m pytest tests/docs/test_capstone_pitch.py -q -p no:warnings`
Expected: `test_console_screens_placed` PASS, `test_every_source_slide_has_a_home`만 FAIL.

- [ ] **Step 4: 화면 가독성 확인**

`msdeck_render`의 해당 장 PNG를 열어, 화면 안 탭 이름·수치 글자를 읽을 수 있는지 본다. 화면 3개짜리(`console-evidence-decision`)가 안 읽히면 화면 폭을 넓히거나 포인트 글을 줄인다. 그래도 안 되면 같은 topic으로 2장으로 나누고 두 번째 장 id를 `console-evidence-decision-2`로 한다(테스트는 첫 장 기준이라 `CONSOLE`의 그 항목에서 옮긴 파일을 새 id로 나눠 적는다).

- [ ] **Step 5: 커밋**

```bash
git add docs/deck/capstone-pitch*
git commit -m "feat(deck): 피치 장표 3막 데모와 콘솔 화면"
```

---

### Task 4: 4막 기술 가치

**Files:** Modify `docs/deck/capstone-pitch.yaml`

**Interfaces:** Produces: `sec-tech`, `architecture`, `policy-engine`, `grounded-opinion`, `post-loan-monitoring`, `responsible-ai`, `ms-tech-summary`.

- [ ] **Step 1: 장 작성**

- `architecture`: `docs/deck/assets/architecture-overview.png`를 크게 넣고 핵심 흐름 2\~3줄. "대출 기관의 Azure 구독 안에서" 도는 구조로 말한다.
- `policy-engine`·`grounded-opinion`·`post-loan-monitoring`·`responsible-ai`: 현행 28\~31장. 사설망·무키 인증·IaC는 "기관 환경 안에서"로 말한다.
- `ms-tech-summary`(beat proof): 한 장에 Azure 구성 세 묶음(컴퓨트·네트워크·보안 / 데이터·관측·IaC / Foundry·AI 게이트웨이)과 현행 39장 실배포 원칙 7가지의 제목만. 현행 35장의 "다른 구독에 명령 몇 개로 재현"을 기관 설치 근거로 한 줄 넣는다. 상세는 부록에 있다고 노트에서 말한다.
- 막 합계 약 10분.

- [ ] **Step 2: 빌드·lint·render** — Task 2 Step 2와 같은 방식으로 이 막 장만.

- [ ] **Step 3: 테스트**

Run: `python -m pytest tests/docs/test_capstone_pitch.py -q -p no:warnings`
Expected: `test_every_source_slide_has_a_home`만 FAIL.

- [ ] **Step 4: 커밋**

```bash
git add docs/deck/capstone-pitch*
git commit -m "feat(deck): 피치 장표 4막 기술 가치"
```

---

### Task 5: 5막 비즈니스 가치와 요청

**Files:** Modify `docs/deck/capstone-pitch.yaml`

**Interfaces:** Produces: `sec-value`, `lender-value`, `poc`, `three-parties`, `adoption`, `closing`.

- [ ] **Step 1: 장 작성**

- `lender-value`(beat outcome): 네 가지 — 승인 확대(은행 데이터만 보면 탈락할 셀러), 숨은 위험 차단(선정산 양도·정산 보류 등), 소액 심사 원가(수작업 $3,500/건 문헌 가정 vs 기술비 약 $1.48/건 계산값), 속도(약 2주 → 자동 구간 p95 약 2.9분). 꼬리표는 짧게.
- `poc`(beat proof): Global Constraints의 `poc` 문장을 그대로 싣고, 아래에 기회 장면·위험 장면 하나씩을 "은행 데이터만 볼 때 → 마켓 데이터 반영 후" 개념 그림(`before_after` 또는 `compare`)으로. 장면 이름 목록·수치 상세는 넣지 않고 "8개 장면 상세는 부록"으로 넘긴다. 노트에도 합성 시나리오임을 한 번 말한다.
- `three-parties`(outcome): 주체는 셀러·마켓플레이스·대출 기관, AMALend는 대출 기관에 플랫폼을 공급하는 위치.
- `adoption`(next): 파트너 금융기관 구독에 설치 → 섀도 모드(기존 심사와 나란히, 결정에 영향 없음) → 통과 지표 합의(현행 38장의 공정성·조기경보 선행·처리 시간·단가 등) → 확대. 대조군은 "기관의 기존 스코어카드". 한계는 여기서 "파일럿에서 확인할 지표"로 정직하게 말한다.
- `closing`(next): 파일럿 참여 요청 한 문장으로 끝낸다. 마지막 노트도 이 요청으로 끝낸다.
- 막 합계 약 7분.

- [ ] **Step 2: 빌드·lint·render** — 이 막 장만.

- [ ] **Step 3: 테스트**

Run: `python -m pytest tests/docs/test_capstone_pitch.py -q -p no:warnings`
Expected: `test_synthetic_mentioned_only_on_poc`가 "반드시 있다" 단언까지 PASS, `test_every_source_slide_has_a_home`만 FAIL.

- [ ] **Step 4: 커밋**

```bash
git add docs/deck/capstone-pitch*
git commit -m "feat(deck): 피치 장표 5막 비즈니스 가치와 파일럿 요청"
```

---

### Task 6: 부록

**Files:** Modify `docs/deck/capstone-pitch.yaml`

**Interfaces:** Produces: `sec-appendix`와 `ap-*` 17장.

- [ ] **Step 1: 장 작성**

현행 7·19\~27·32\~36·39장을 내용 그대로 옮긴다(부록은 출처·run ID·한계를 밝혀도 된다). 모두 `optional: true`. `ap-ops`에는 `console-system-health-flow.png`. `ap-rubric`은 평가 기준(A1\~A7, B3, B6·B7, C1, Section D) ↔ 새 장 id·제목 대응표 한 장으로, 현행 2·40장과 `capstone.script.md`에 있던 대응 내용을 옮긴다. 노트는 질의응답 요지만.

- [ ] **Step 2: 빌드·lint** — 부록 장만 lint. 표가 넘치면 글을 줄이거나 장을 나눈다(나눈 장 id는 `ap-…-2`).

- [ ] **Step 3: 테스트**

Run: `python -m pytest tests/docs/test_capstone_pitch.py -q -p no:warnings`
Expected: 전부 PASS.

- [ ] **Step 4: 커밋**

```bash
git add docs/deck/capstone-pitch*
git commit -m "feat(deck): 피치 장표 부록과 평가 기준 대응표"
```

---

### Task 7: 전체 검증과 산출물 커밋

**Files:** Modify `docs/deck/capstone-pitch.yaml`(시간·문구 조정), `README.md`(Task 1에서 넣은 행), 빌드 산출물.

- [ ] **Step 1: 발표 시간**

`msdeck_script(target=<yaml>)`를 실행해 처음부터 끝까지 읽는다. `sec-appendix` 앞 장들의 시간 합이 43\~45분이고 막별 목표(Global Constraints)에서 ±1분 안인지 확인한다. 벗어나면 노트를 줄이거나 늘린다. 넘치면 `post-loan-monitoring`을 부록으로 옮기는 것까지만 허용한다. script-* 경고(연결·구어체)를 고친다.

- [ ] **Step 2: 전체 빌드·lint**

`msdeck_build`(전체, lint·render 켬). Expected: lint 오류 0, 경고 0(남는 경고는 이유를 커밋 메시지 본문에 적는다).

- [ ] **Step 3: 시각 검토**

`contact_sheet.png`와 장별 PNG를 본다: 장마다 메시지 하나, 콘솔 화면 가독성, 넘침·겹침 없음, 표지에 합성 배너 없음.

- [ ] **Step 4: 노출 검사**

Run: `python -m pytest tests/docs -q -p no:warnings`
Expected: 전부 PASS.
추가로 `docs/deck/capstone-pitch.script.md`에서 "합성"을 검색해, 본편 구간에서는 `cover`·`poc` 노트와 `질의응답 참고:` 줄에만 나오는지 눈으로 확인한다.

- [ ] **Step 5: README 행 확정**

Task 1에서 넣은 행의 설명에 최종 장수(본편·부록)와 발표 시간을 채운다.

- [ ] **Step 6: 커밋**

```bash
git add docs/deck/capstone-pitch* README.md
git commit -m "feat(deck): AMALend 피치 장표 빌드와 45분 발표 노트"
```
