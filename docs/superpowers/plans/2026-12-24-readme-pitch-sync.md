# README 발표본 정보 동기화 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**목표:** README의 피치 장표 정보를 빌드 값과 맞추고, 어긋나면 테스트가 잡게 한다.

**구조:** `tests/docs/test_capstone_pitch.py`에 README 대조 테스트 1개를 추가하고 `README.md` 세 곳(22~24행 그림 설명, 81행 옛 덱, 82행 피치 덱)을 고친다.

**기술:** Python 3, pytest, `pitchdeck.build.timing`.

**스펙:** `docs/superpowers/specs/2026-12-24-readme-pitch-sync-design.md`

## 전역 제약

- 수치는 빌드 출력에서만: 총 69장, 본편 47장, 부록 22장, 예상 약 59분 53초(말 약 51분 48초 + 영상 4편 약 8분 05초).
- 마크다운 범위 물결은 `\~`, 표 셀 안 파이프는 `\|`.
- 장표(YAML·PPTX)와 데모 문서는 건드리지 않는다.

## 검토 초점

1. README 피치 행을 못 찾으면 테스트가 조용히 통과하지 않고 실패해야 한다 — Task 1 Step 1의 `assert row`.
2. 옛 덱 행(`capstone.pptx`)의 "40장"·"85분"이 피치 행 검사에 섞이면 안 된다 — 행을 `capstone-pitch.pptx` 링크로 한정.
3. 문구만 바꾸고 숫자는 그대로면 테스트가 깨지지 않아야 한다 — 숫자만 대조.

---

### Task 1: README 피치 장표 수치 동기화

**Files:**
- Modify: `README.md:22-24`, `README.md:81-82`
- Test: `tests/docs/test_capstone_pitch.py` (파일 끝에 추가)

**Interfaces:**
- 사용: `load() -> dict`(스펙), `pitchdeck.build.timing(spec) -> dict`(`"main"` 본편 초), `pitchdeck.build.mmss(sec) -> "59분 53초"`, `ROOT`.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_readme_pitch_row_matches_build():
    spec = load()
    slides = spec["slides"]
    main = [s for s in slides if not s.get("optional")]
    row = next((l for l in (ROOT / "README.md").read_text(encoding="utf-8").splitlines()
                if "capstone-pitch.pptx" in l), "")
    assert row, "README에 피치 장표 행이 없음"
    assert f"총 {len(slides)}장" in row
    assert f"본편 {len(main)}장" in row
    assert f"부록 {len(slides) - len(main)}장" in row
    assert mmss(timing(spec)["main"]) in row  # from pitchdeck.build import mmss
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/docs/test_capstone_pitch.py::test_readme_pitch_row_matches_build -q`
Expected: FAIL (`총 69장` 없음)

- [ ] **Step 3: README 수정**
  - 82행: "공식 발표본", 본편 47장 · 부록 22장, 총 69장, 60분 목표, 예상 약 59분 53초(말 약 51분 48초 + 영상 4편 약 8분 05초).
  - 81행: `capstone.pptx`를 "이전 판(참고)"으로 표시.
  - 24행 문단 끝: 2026-12-24 워커 데이터 평면 권한 분리는 그림 이후 변경이라는 한 문장 + `docs/architecture.md` 해당 위치 링크.

- [ ] **Step 4: 통과 확인**

Run: `python -m pytest tests/docs -q`
Expected: 362 passed

- [ ] **Step 5: 커밋**

```bash
git add README.md tests/docs/test_capstone_pitch.py docs/superpowers/specs/2026-12-24-readme-pitch-sync-design.md docs/superpowers/plans/2026-12-24-readme-pitch-sync.md
git commit -m "docs(readme): 피치 장표 수치·공식 발표본 표시 동기화"
```
