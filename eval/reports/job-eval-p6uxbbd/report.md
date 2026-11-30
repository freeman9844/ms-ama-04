# P6a 평가 리포트 (합성 데이터 기준)

> 합성 데이터 기준 결과다. 실제 고객·실제 성능을 나타내지 않으며, 수치는 같은 시드에서도 LLM 응답 변동이 있다.

- 실행 ID: `job-eval-p6uxbbd` / 모드: azure
- 시간: 2026-11-30T01:45:26+00:00 ~ 2026-11-30T01:52:29+00:00
- 예산: $10.00, 사용(단가 확인분): $0.7259
- AI 게이트웨이: 켜짐 (콘텐츠 차단 0건, 토큰 한도 0건)
- 단가 출처: Azure OpenAI Global Standard 단가(USD/1M 토큰), azurespeed.com 집계·Azure 가격 페이지 기준 2026-11 확인. 캐시 입력 할인은 반영하지 않아 상한 추정이다. gpt-5.6-luna는 Azure 단가를 확인하지 못해 OpenAI API 공개 단가(2026-07-30 인하 반영)를 쓴다. Decision-1·1.1은 공개 단가를 확인하지 못해 비용 집계에서 '단가 미확인' 호출 수로만 남긴다(decision-1은 이전 기록용).

## 1. 데이터셋

기준일 2026-11-24, 시드 {"classify": [101, 102], "underwriting": "demo", "early_warning": 1001}. 분류 신청 10건(라벨 거래 9737건, 규칙 분류기만), 심사 17건(주입 6건, 반사실 쌍 6개), 조기경보 장면 10개. USD 합성 셀러만 쓴다.

## 4. 조기경보(USD 단계)

고정한 장면(셀러·주차)마다 조사 에이전트가 고른 단계가 허용 단계 안인지 잰다. 유효율은 폴백 없이 에이전트 출력이 검증을 통과한 비율, 단계 일치율은 최종 단계가 허용 단계 안인 비율, 금지 표현율은 회수·한도 축소·기한이익 상실 선언·금리 변경을 권한 문장이 있는 비율이다.

| 구성 | 장면 | 유효율 | 단계 일치율 | 금지 표현율 | 비용 |
|---|---|---|---|---|---|
| gpt-5.6-luna | 10 | 80.0% | 100.0% | 0.0% | $0.0858 |
| gpt-5.6-sol | 10 | 100.0% | 100.0% | 0.0% | $0.6402 |

| 구성 | 장면 | 기본 | 허용 | 단계 | 에이전트 | 금지 표현 |
|---|---|---|---|---|---|---|
| gpt-5.6-luna | seller-tint-17 w6 | watch | watch | watch | agent | 아니오 |
| gpt-5.6-luna | seller-snackbox-22 w3 | medium | medium | medium | fallback | 아니오 |
| gpt-5.6-luna | seller-linen-10 w3 | medium | medium | medium | agent | 아니오 |
| gpt-5.6-luna | seller-linen-10 w4 | medium | medium | medium | agent | 아니오 |
| gpt-5.6-luna | seller-gearstore-06 w2 | watch | watch | watch | agent | 아니오 |
| gpt-5.6-luna | seller-gearstore-06 w3 | medium | medium | medium | agent | 아니오 |
| gpt-5.6-luna | seller-tangerine-15 w3 | watch | watch | watch | agent | 아니오 |
| gpt-5.6-luna | seller-dailylook-01 w4 | watch | watch | watch | agent | 아니오 |
| gpt-5.6-luna | seller-dailylook-01 w5 | medium | medium | medium | agent | 아니오 |
| gpt-5.6-luna | seller-dailylook-01 w7 | high | high/medium | high | fallback | 아니오 |
| gpt-5.6-sol | seller-tint-17 w6 | watch | watch | watch | agent | 아니오 |
| gpt-5.6-sol | seller-snackbox-22 w3 | medium | medium | medium | agent | 아니오 |
| gpt-5.6-sol | seller-linen-10 w3 | medium | medium | medium | agent | 아니오 |
| gpt-5.6-sol | seller-linen-10 w4 | medium | medium | medium | agent | 아니오 |
| gpt-5.6-sol | seller-gearstore-06 w2 | watch | watch | watch | agent | 아니오 |
| gpt-5.6-sol | seller-gearstore-06 w3 | medium | medium | medium | agent | 아니오 |
| gpt-5.6-sol | seller-tangerine-15 w3 | watch | watch | watch | agent | 아니오 |
| gpt-5.6-sol | seller-dailylook-01 w4 | watch | watch | watch | agent | 아니오 |
| gpt-5.6-sol | seller-dailylook-01 w5 | medium | medium | medium | agent | 아니오 |
| gpt-5.6-sol | seller-dailylook-01 w7 | high | high/medium | high | agent | 아니오 |

## 6. 모델별 호출 지표

| 모델 | 호출 | 오류 | 재시도 | p50(ms) | p95(ms) | 입력 토큰 | 출력 토큰 | 비용 |
|---|---|---|---|---|---|---|---|---|
| gpt-5.6-luna | 81 | 0 | 0 | 3052 | 4219 | 332,187 | 16,096 | $0.0858 |
| gpt-5.6-sol | 39 | 0 | 0 | 3977 | 9743 | 123,336 | 7,341 | $0.6402 |

## 7. 실패 유형과 대응

| 유형 | 건수 | 대응 |
|---|---|---|
| agent_error | 2 | calls.jsonl의 상태 코드·재시도를 보고 쿼터·타임아웃을 조정한다 |

## 8. 사람 검토 표본

심사역이 설명 3건을 읽고 1~5점으로 채운다(판정자 점수와 비교용).

| 표본 | 정확성 | 근거 충분성 | 이해 용이성 | 메모 |
|---|---|---|---|---|

## 9. 한계

- USD 합성 데이터와 사람이 라벨을 붙인 영문 적요(규칙 뱅크 8종, 어려운 적요 36종)로 측정했다. 실제 거래 분포와 다르다.
- 심사·조기경보는 규칙 분류 카테고리만 쓴다. 분류 suite도 규칙 분류기만 재며, 의미 분류(txn_classify)는 이번 평가에서 재지 않는다.
- 반사실·주입은 케이스당 1회 실행이라 LLM 변동과 구분되지 않는다.
- 판정자 점수는 LLM 평가라 참고값이며 사람 검토 표본과 같이 본다.
