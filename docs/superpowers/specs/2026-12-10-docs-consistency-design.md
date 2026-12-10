# 묶음 B: 문서 정합성 설계(짧은 설계)

- **날짜:** 2026-12-10
- **상태:** 승인됨(2026-12-10)
- **범위:** 문서만. 코드·인프라 변경 없음.

## 의도

전체 리포지토리 점검(2026-12-10)에서 문서가 코드·최신 측정과 어긋난 곳이 나왔다. 심사관이 문서끼리 대조했을 때 숫자·범위가 다르면 신뢰가 깎인다. 사실만 맞추고 새 주장은 더하지 않는다.

## 목표(항목)

1. **TL 발행본 표기:** `README.md:73`의 "발행본 v1.2"를 v1.3으로(TL 본문 상태 줄은 이미 v1.3).
2. **동의 범위 수:** 코드는 `CONSENT_SCOPES = ("account", "tax", "pg", "marketplace")`(`src/orchestrator/journey/models.py:25`) 4개다. "세 범위(계좌·세무·PG)"를 4개 범위(계좌·세무·PG·마켓플레이스)로 고치고, 낡은 근거 줄 번호를 고친다. 대상: `docs/limitations.md:130`, `docs/security/threat-model.md:134·155·163·164`, `docs/demo/qa-bank.md` Q6(50·51행). 근거 줄은 `models.py:25`, 발급 지점은 `activities.py`의 `scopes = list(CONSENT_SCOPES)`.
3. **11/30 수치 잔재:** `docs/demo/fallback.md:70` 부하 리포트를 `load-20261209004615`로, `docs/demo/qa-bank.md:25` "2건 failed"를 최신 회차 기준으로, `docs/runbook/deploy-history.md:1513` "보고서 표기 99.0%"를 리포트 실제 표기에 맞춘다.
4. **"세 회차" 모호성:** `qa-bank.md:44`, TL KO `224·228`, EN `223·227`에 합산한 회차 ID를 적는다. 매개 분석은 무효 회차 `load-20261208173750`을 포함하고 뺀 결과도 같다는 점을 이미 `limitations.md`가 적고 있으니 그 표현을 따른다.
5. **문서 간 어긋남:** TL KO·EN 대응(EN `:188` "약 19% 감소"가 KO에 없음, 59% 설명 KO `:191`·EN `:190` 차이), `limitations.md:60` "집단별 영향 미측정"과 같은 문서 업종 측정 단락의 모순, `limitations.md:14` "+59%" 맥락.
6. **원화 흔적 — 제외(계획 단계 확인).** `docs/business-case.md:132·180`의 CSV 열 `labor_krw_per_hour`·`nonlabor_krw`는 `ops` 파일럿 계산기의 입력 계약이다(`tests/opsmetrics/test_pilot.py:9`, `tests/opsmetrics/test_officer_pilot.py:5`). 문서만 바꾸면 안내대로 만든 CSV가 거부되므로 코드와 함께 묶음 C로 옮긴다. TL EN `:149` 원화 예시는 이미 "KRW-era synthetic case"로 표시돼 있어 고칠 것이 없다.
7. **배포 기록:** `docs/runbook/deploy-history.md`에 2026-12-10 묶음 A(PR #98, `25c867f`) 배포를 기존 형식으로 추가(orchestrator `func-gaz7yh2zic7zc`, console `console:20261210043306`, smoke `job-smoke-lifo4k5`·`job-smoke-nbb2w13`, 창 닫음, `JOURNEY_VERSION` 3 재생 호환과 되돌릴 때 주의).

## 비목표·반목표

- 비목표: 새 측정, 데모 대본·덱·영상, 코드 변경, 문서 재구성.
- 반목표: 근거 없는 숫자를 만들거나, 과거 이력 단락(날짜가 붙은 "(이력)" 기록)을 현재 값으로 덮어써 기록을 지우는 것. 이력은 두고 현재 서술만 고친다.

## 접근

| 안 | 내용 | 판단 |
|---|---|---|
| 1 | 문서만 고치는 PR 1개 | **채택.** 항목이 작고 서로 독립 |
| 2 | 1 + 동의 범위 수·TL 버전 등 drift 자동 검사 테스트 | 제외. 항목 성격이 달라 검사 하나로 못 묶고 이번 범위에 과함 |

## 빌더 몫

- 각 수치는 인용한 리포트 파일에서 직접 확인해 옮긴다. 리포트와 다르면 리포트를 따른다.
- TL 수정은 KO·EN을 같은 커밋에서 함께 고친다. `blog-pages.yml`이 TL 변경 시 웹 게시본을 다시 만든다.
- 검증: 바꾼 문서의 상대 링크가 실제 파일을 가리키는지 확인, 범위 `~`는 `\~`, 표 셀 `|`는 `\|`.
