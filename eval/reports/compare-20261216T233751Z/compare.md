# 분석 모델 후보 비교

기준선: gpt-5.6-sol — 검토 통과율 0.9412, 반사실 0.75, 건당 $0.134976, p95 27187ms (job-eval-vt80bia)

선택: gpt-5.6-sol (job-eval-vt80bia, full)

| 실행 | 자리 | 모델 | 판정 | 검토 통과율 | p95(ms) | 건당 비용(USD) | 사유 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| job-eval-vt80bia | full | gpt-5.6-sol | eligible | 0.9412 | 27187 | 0.134976 | - |
| job-eval-vt80bia | mini | gpt-5.6-luna | below_quality | 0.8235 | 12140 | 0.013954 | below_quality: 검토 통과율 0.8235 < 0.9412; below_quality: 1회차 근거율 0.8824 < 1.0; needs_counterfactual: 반사실 일관성 미측정(full 자리 확인 회차 필요) |
| job-eval-17i61v3 | full | gpt-6.2-sol | incompatible | - | - | - | incompatible: 심사 평가 0건 |
| job-eval-17i61v3 | mini | gpt-6-luna | incompatible | - | - | - | incompatible: 심사 평가 0건 |
| job-eval-uyfs4a5 | full | gpt-6.2-astra | incompatible | - | - | - | incompatible: 심사 평가 0건 |
| job-eval-uyfs4a5 | mini | gpt-6.1-terra | incompatible | - | - | - | incompatible: 심사 평가 0건 |
| job-eval-qd3ujg4 | full | gpt-6.3-astra | incompatible | - | - | - | incompatible: 심사 평가 0건 |
| job-eval-qd3ujg4 | mini | MAI-Thinking-1 | incompatible | - | - | - | incompatible: 심사 평가 0건 |
