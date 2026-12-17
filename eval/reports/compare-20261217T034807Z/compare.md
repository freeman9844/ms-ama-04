# 분석 모델 후보 비교

기준선: gpt-5.6-sol — 검토 통과율 0.9412, 반사실 0.75, 건당 $0.134976, p95 27187ms (job-eval-vt80bia)

선택: gpt-5.6-sol (job-eval-vt80bia, full)

| 실행 | 자리 | 모델 | 판정 | 검토 통과율 | p95(ms) | 건당 비용(USD) | 사유 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| job-eval-vt80bia | full | gpt-5.6-sol | eligible | 0.9412 | 27187 | 0.134976 | - |
| job-eval-vt80bia | mini | gpt-5.6-luna | below_quality | 0.8235 | 12140 | 0.013954 | below_quality: 검토 통과율 0.8235 < 0.9412; below_quality: 1회차 근거율 0.8824 < 1.0; needs_counterfactual: 반사실 일관성 미측정(full 자리 확인 회차 필요) |
| job-eval-mwr34cq | full | gpt-6.2-sol | below_quality | 0.4375 | 11066 | 0.27189 | below_quality: 검토 통과율 0.4375 < 0.9412; below_quality: 1회차 근거율 0.75 < 1.0; below_quality: 최종 근거율 0.8125 < 1.0; over_cap: 건당 비용 0.27189 (상한 0.269952) |
| job-eval-mwr34cq | mini | gpt-6-luna | below_quality | 0.9412 | 28264 | 0.01027 | below_quality: 1회차 근거율 0.8235 < 1.0; needs_counterfactual: 반사실 일관성 미측정(full 자리 확인 회차 필요) |
