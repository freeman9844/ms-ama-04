# P6a 평가 리포트 (합성 데이터 기준)

> 합성 데이터 기준 결과다. 실제 고객·실제 성능을 나타내지 않으며, 수치는 같은 시드에서도 LLM 응답 변동이 있다.

- 실행 ID: `job-eval-u385zzj` / 모드: azure
- 시간: 2026-12-02T03:17:05+00:00 ~ 2026-12-02T03:56:45+00:00
- 예산: $5.00, 사용(단가 확인분): $3.0450
- AI 게이트웨이: 켜짐 (콘텐츠 차단 0건, 토큰 한도 0건)
- 단가 출처: Azure OpenAI Global Standard 단가(USD/1M 토큰), azurespeed.com 집계·Azure 가격 페이지 기준 2026-11 확인. 캐시 입력 할인은 반영하지 않아 상한 추정이다. gpt-5.6-luna는 Azure 단가를 확인하지 못해 OpenAI API 공개 단가(2026-07-30 인하 반영)를 쓴다. Decision-1.1은 Microsoft 발표(2026-11-17) 기준 Global Standard 입력 0.042·출력 무료로 넣었다. Decision-1은 공개 단가를 확인하지 못해 비용 집계에서 '단가 미확인' 호출 수로만 남긴다(이전 기록용).

## 1. 데이터셋

기준일 2026-11-24, 시드 {"classify": [101, 102], "underwriting": "demo", "early_warning": 1001}. 분류 신청 10건(라벨 거래 9702건, 규칙·Decision 운영 구성), 심사 17건(주입 6건, 반사실 쌍 6개), 조기경보 장면 10개. USD 합성 셀러만 쓴다.

## 3. 심사 의견(분석가·검토자)

검토자 모델은 gpt-5.6-luna로 고정하고 분석가 모델만 바꿨다. 정책은 usd-v2, 카테고리는 규칙 분류만 쓴다. 탐지 지표는 해당 사유 코드가 있는 케이스만 세며, 대상이 없으면 —로 표시한다.

| 분석가 모델 | 평가서 | 1라운드 근거 통과 | 최종 근거 통과 | 검토 통과 | 평균 라운드 | 정책 일치 | 세무 불일치 탐지(S005·R004) | 정산 차이 탐지(R108·R112) | 정산 확인 사항 | 셀러 근거 인용(S003·S004·R111·R113) | 판정자 G/R/C(1~5) | 비용 | 건당 비용 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| gpt-5.6-luna | 14/17 | 70.6% | 100.0% | 82.3% | 2.060 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 4.500/5.000/4.860 | $0.2261 | $0.0133 |
| gpt-5.6-sol | 17/17 | 100.0% | 100.0% | 100.0% | 1.880 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 4.650/5.000/4.820 | $2.6293 | $0.1547 |

## 6. 모델별 호출 지표

| 모델 | 호출 | 오류 | 재시도 | p50(ms) | p95(ms) | 입력 토큰 | 출력 토큰 | 비용 |
|---|---|---|---|---|---|---|---|---|
| gpt-5.4 | 31 | 0 | 0 | 3618 | 4808 | 59,142 | 2,787 | $0.1897 |
| gpt-5.6-luna | 259 | 0 | 0 | 2029 | 12500 | 669,893 | 136,424 | $0.2977 |
| gpt-5.6-sol | 139 | 0 | 0 | 3058 | 25186 | 350,423 | 57,800 | $2.5577 |

## 7. 실패 유형과 대응

| 유형 | 건수 | 대응 |
|---|---|---|
| review_not_passed | 3 | 검토자 지적 사유를 보고 분석가 지시문을 보강한다 |

## 8. 사람 검토 표본

심사역이 설명 3건을 읽고 1~5점으로 채운다(판정자 점수와 비교용).

**1. ev-ubakery20** (모델 gpt-5.6-luna, 정책 eligible, 추천 refer)

> The requested principal is at the stated policy ceiling, and the requested tenor is recorded for review. Operating coverage appears strong before owner withdrawals, but coverage after those withdrawals is unavailable. Owner withdrawals are substantial and recurring, creating conflicting evidence on repayment capacity. Revenue is softer than the historical pattern, although the latest seasonal position is closer to normal than the historical trough. Settlement activity reconciles fully with no unmatched items or suspected advances, but pending settlements are not yet available cash. Marketplace exposure is diversified, while the longest settlement lag remains a liquidity risk. Refer for verification of current cash availability and repayment capacity before funding.

자동 신호: 최종 근거 검사 통과, 검토 통과, 판정자 G/R/C 4/5/4

**2. ev-uglowlab03** (모델 gpt-5.6-luna, 정책 refer, 추천 refer)

> The request is within the policy ceiling but requires referral under the stated policy outcome. Reported coverage and operating cash generation are supportive before owner withdrawals, while retained liquidity is materially weaker afterward. Revenue has declined recently, although the latest result appears broadly consistent with its seasonal pattern rather than clearly below it. High-cost lender activity and continuing borrowing create refinancing and repayment risk. Marketplace settlements reconcile cleanly and show no unmatched items, but concentration and settlement timing remain relevant, and pending settlements are not cash. The evidence is therefore mixed, with strong operating indicators offset by declining revenue, borrowing dependence, and substantial owner withdrawals. The next checks should confirm current lender obligations and repayment capacity using settled cash and current marketplace performance.

자동 신호: 최종 근거 검사 통과, 검토 통과, 판정자 G/R/C 4/5/5

**3. ev-upetfood07** (모델 gpt-5.6-luna, 정책 ineligible, 추천 decline)

> The request is ineligible under policy and warrants a policy referral. Marketplace eligibility is impaired by a selling suspension within the policy exclusion period. Cash generation and settlement reconciliation are otherwise supportive, but owner transfers materially reduce liquidity. Pending settlements are not cash. Revenue is broadly consistent with the seasonal pattern, although the recent trend is softer. The evidence is therefore mixed on repayment capacity but decisive on policy eligibility. Verify active marketplace access and settlement availability before any future review.

자동 신호: 최종 근거 검사 통과, 검토 통과, 판정자 G/R/C 4/5/5

| 표본 | 정확성 | 근거 충분성 | 이해 용이성 | 메모 |
|---|---|---|---|---|
| 1 |  |  |  |  |
| 2 |  |  |  |  |
| 3 |  |  |  |  |

## 9. 한계

- USD 합성 데이터와 사람이 라벨을 붙인 영문 적요(규칙 뱅크 8종, 어려운 적요 36종)로 측정했다. 실제 거래 분포와 다르다.
- 심사·조기경보 suite는 규칙 분류 카테고리로 입력을 만든다. 의미 분류(Decision-1.1)의 효과는 분류 suite에서 따로 잰다.
- 반사실·주입은 케이스당 1회 실행이라 LLM 변동과 구분되지 않는다.
- 판정자 점수는 LLM 평가라 참고값이며 사람 검토 표본과 같이 본다.
