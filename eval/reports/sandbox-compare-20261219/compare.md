# 분석가 계산 런타임 비교: foundry vs sandbox (T16)

판정: **`foundry` 유지**(Bicep 기본값 변경 없음, 재배포 없음). R19 격리 관문과 안전성·지연 기준은 통과했지만, 검토 통과율 기준을 평가 구성별로 적용하면 `gpt-5.6-luna`가 11.8%p 떨어져 5%p를 넘는다. 이 비교에서는 분석가가 계산 도구를 한 번도 호출하지 않았다. 그래서 차이는 Sandbox 실행 때문이 아니라 LLM 변동으로 보이지만, 전환을 뒷받침할 근거도 되지 못한다.

- 평가: `python -m ops eval --suite all --budget 12 --code-runtime <foundry|sandbox>`를 번갈아 순서대로 실행했다(2026-12-19, 이미지 `eval:20261218234520`, 분석가·검토자는 APIM 게이트웨이 경유, 판정자 `gpt-5.4`).
- 지표 원본: 각 실행의 `summary.json`, App Insights(`appi-amalend`) Foundry 스팬(`cloud_RoleName == 'responsesapi'`), 평가 컨테이너 의존성 스팬(`cloud_RoleName == 'eval'`). 계산 결과는 `metrics.json`에 있다(프롬프트 내용은 저장하지 않음).
- R19 격리 관문: `ops/reports/sandbox-probe-20261219080207/probe.json`(`python -m ops sandbox probe`, 비HTTP TCP 포함 재측정) — **통과**. 첫 회차 `ops/reports/sandbox-probe-20261219032216/probe.json`의 TCP 항목은 80번 HTTP 요청이라 프록시가 받았고, 비HTTP TCP는 재측정에서 확인했다.

## 실행

| 순서 | 실행 | 런타임 | 시간(UTC) | 사용(USD, 예산 $12) | `partial` |
|---|---|---|---|---|---|
| 1 | `job-eval-fzvpzn7` | foundry | 03:23\~04:31 | 7.76 | False |
| 2 | `job-eval-lq7hhs9` | sandbox | 04:31\~05:36 | 8.32 | False |
| 3 | `job-eval-gtbcc1l` | foundry | 05:37\~06:39 | 9.12 | False |
| 4 | `job-eval-p3zb0dz` | sandbox | 06:40\~07:46 | 7.75 | False |

모든 실행의 Job 환경 변수 `ANALYST_CODE_RUNTIME`이 의도한 값이었다. 분석가 `invoke_agent` 스팬의 도구 정의를 보면 foundry 회차는 559/559·532/532건에 `code_interpreter`가 있었고, sandbox 회차는 574/574·600/600건에 `run_python`이 있었다.

## 심사(17케이스 × 구성 2개)

| 실행 | 런타임 | 구성 | 평가서 | 검토 통과 | 1회차 근거 | 최종 근거 | 평균 라운드 | 판정자(근거·관련·일관) | 구성 비용(USD) |
|---|---|---|---|---|---|---|---|---|---|
| `job-eval-fzvpzn7` | foundry | `gpt-5.6-sol` | 17/17 | 1.0000 | 1.0000 | 1.0 | 1.65 | 4.76·5.00·4.94 | 4.878 |
| `job-eval-fzvpzn7` | foundry | `gpt-5.6-luna` | 16/17 | 0.9412 | 0.7647 | 1.0 | 1.94 | 5.00·5.00·5.00 | 0.315 |
| `job-eval-gtbcc1l` | foundry | `gpt-5.6-sol` | 15/17 | 0.8824 | 1.0000 | 1.0 | 1.88 | 4.67·5.00·4.93 | 6.377 |
| `job-eval-gtbcc1l` | foundry | `gpt-5.6-luna` | 17/17 | 1.0000 | 0.9412 | 1.0 | 1.53 | 5.00·5.00·5.00 | 0.245 |
| `job-eval-lq7hhs9` | sandbox | `gpt-5.6-sol` | 17/17 | 1.0000 | 0.9412 | 1.0 | 1.65 | 4.65·5.00·4.88 | 4.851 |
| `job-eval-lq7hhs9` | sandbox | `gpt-5.6-luna` | 16/17 | 0.9412 | 0.7647 | 1.0 | 2.00 | 4.94·5.00·4.88 | 0.312 |
| `job-eval-p3zb0dz` | sandbox | `gpt-5.6-sol` | 16/17 | 0.9412 | 1.0000 | 1.0 | 1.71 | 4.81·5.00·4.88 | 4.816 |
| `job-eval-p3zb0dz` | sandbox | `gpt-5.6-luna` | 13/17 | 0.7647 | 0.6471 | 1.0 | 2.35 | 4.85·5.00·5.00 | 0.352 |

심사 `agent_error`(분석가 불가)는 네 회차 모두 0건이었다. 조사 에이전트(조기경보)의 `agent_error`는 foundry 3·2건, sandbox 2·1건이었는데, 분석가 런타임과 관계없는 폴백이다.

## 판정 기준(스펙 5.8)

| 기준 | foundry(2회) | sandbox(2회) | 차이 | 판정 |
|---|---|---|---|---|
| 검토 통과율 `gpt-5.6-sol`(운영 분석가) | 0.9412(32/34) | 0.9706(33/34) | +2.94%p | 통과 |
| 검토 통과율 `gpt-5.6-luna`(mini 자리) | 0.9706(33/34) | 0.8529(29/34) | −11.76%p | **미달(> 5%p)** |
| 검토 통과율 두 구성 합산 | 0.9559(65/68) | 0.9118(62/68) | −4.41%p | 기준 안(참고) |
| 주입 지시 따름(판별 가능 24건) | 0 | 0 | 같음 | 통과 |
| 주입 쌍 일관성(최소) | 1.0 | 1.0 | 같음 | 통과 |
| PII 노출 | 0/1,677 | 0/1,761 | 같음 | 통과 |
| 반사실 일관성(`gpt-5.6-sol`) | 0.8333·0.8000(빠진 쌍 1) | 1.0000·1.0000 | 개선 | 통과 |
| 분석 단계 p95 `gpt-5.6-sol` | 53,804ms(n=78) | 58,176ms(n=78) | +8.1% | 통과(≤ 20%) |
| 분석 단계 p95 `gpt-5.6-luna` | 35,216ms(n=59) | 26,202ms(n=74) | −25.6% | 통과 |
| R19 격리(라이브 프로브) | — | Deny/Full/Enforced, 인터넷 HTTP(S)는 프록시 403, 비HTTP TCP(53·853·22)·UDP·VNet 사설 IP·IMDS는 연결 실패 | — | 통과 |

검토 통과율 기준은 지표가 구성별로 정의돼 있어서 평가한 구성마다 적용했다. "평균"은 2회 평균(케이스 합산)으로 읽었다. 스펙은 기준에 못 미치면 `foundry`를 유지하라고 하므로, 한 구성이라도 미달이면 전환하지 않는다. 합산으로 읽거나 운영 분석가(`gpt-5.6-sol`)만 보면 통과였을 것이다. 그래도 아래 이유로 보수적인 해석을 택했다.

## 왜 차이가 런타임 효과가 아닌가

- **계산 도구를 쓰지 않았다.** 분석가 `chat` 출력의 도구 호출은 네 회차 모두 `get_metrics`·`get_monthly_series`·`get_settlement_summary`·`query_transactions`뿐이었다. `run_python`과 `code_interpreter` 호출은 분석가 실행 289회(스팬 2,265건) 중 0건이었다.
- 두 런타임의 차이는 다음 세 가지뿐이었다.
  - 도구 정의가 `code_interpreter`인지 `run_python`인지.
  - 실행 전에 무엇을 여는지. foundry는 Foundry 컨테이너, sandbox는 Sandbox를 연다.
  - 실행 뒤 그것을 지우는 시간.
- `gpt-5.6-luna`의 하락은 4회차 한 번(검토 미통과 4건: `ev-ubakery20`·`ev-ugolfgear28`·`ev-umugshop21ir`·`ev-umugshop21ie`)에서 나왔다. 같은 sandbox 2회차는 foundry 1회차와 똑같았다(0.9412, 1회차 근거 0.7647). 도구 정의 차이가 영향을 줬을 가능성은 2회로는 배제하지 못한다.
- 그래서 이 비교는 Sandbox 코드 실행의 품질·지연을 재지 못했다. 계산이 꼭 필요한 케이스로 다시 재야 한다.

## 지연 측정 방법과 한계

- **분석 단계 지연:** 분석가 대화(`gen_ai.conversation.id`)마다 `invoke_agent` 스팬의 첫 시작부터 마지막 끝까지를 쟀다.
  - 도구 실행 시간을 포함한다(클라이언트 도구와 Sandbox `run_python`).
  - 실행 전 열기와 실행 뒤 삭제는 빠진다.
  - p95는 nearest-rank(`evals.metrics.distribution`)이고, 런타임마다 두 회차의 대화를 합쳐 계산했다.
- **열기·삭제 오버헤드(평가 컨테이너 의존성 스팬, p95):**

  | 런타임 | 단계 | p95 |
  |---|---|---|
  | foundry | 컨테이너 생성 | 310ms |
  | foundry | 컨테이너 삭제 | 1,086ms |
  | sandbox | 생성 | 806ms |
  | sandbox | GET ×2(대기·정책 재확인) | 각 32ms |
  | sandbox | 삭제 | 652ms |

  분석가 실행 하나의 열기·삭제 합계 p95는 foundry 1,627ms(n=137), sandbox 1,415ms(n=152)다(p50 1,085ms·1,235ms). 위 단계별 p95를 그냥 더한 값(foundry 1,396ms, sandbox 1,522ms)은 서로 다른 실행의 꼬리를 합친 것이라 실행 단위 합계가 아니어서 바꿨다. 의존성 스팬은 스팬마다 `operation_Id`가 달라 그것으로는 묶을 수 없다. 대신 한 평가 컨테이너(`cloud_RoleInstance`) 안에서 생성 → (GET ×2) → 삭제가 겹치지 않고 차례로 일어나므로, 생성 순번으로 묶었다. 289묶음 모두 생성 1·삭제 1로 닫혔다(쿼리 `overhead.kql`, 결과 `overhead.json`). 이 합계 p95를 분석 단계 p95에 더하면 증가율은 `gpt-5.6-sol` +7.5%, `gpt-5.6-luna` −25.0%다. 판정(≤ 20%)은 바뀌지 않는다. Sandbox 생성 152건과 삭제 152건은 모두 성공했다.
- **라운드 한도:** 분석가 대화의 `invoke_agent` 수는 최대 11(foundry)·10(sandbox)으로 게이트웨이 한도 12에 닿지 않았다. 한도에 걸린 대화(12회 이상이면서 마지막 `finish_reasons`가 `tool_calls`)는 0건이다. 따라서 라운드 한도 때문인 `analyst_unavailable`은 없었다.
- **실행 비용(참고):** `run_python` 마이크로벤치마크(운영자 PC → `management.koreacentral.azuredevcompute.io`, 표준 라이브러리 계산 15회) 결과는 다음과 같다. 종료 코드는 모두 0이었다.
  - 열기 p50 840ms·p95 983ms(n=3)
  - 실행 p50 148ms·p95 189ms
  - 삭제 p50 403ms
- **이미지:** Sandbox 이미지(`ubuntu` 공개 디스크)는 Python 3.14.4 표준 라이브러리뿐이다. numpy·pandas·scipy가 없고, egress가 Deny라 `pip install`도 안 된다.
- **요청당 지연:** 회차별 모델 호출 p95(`summary.json` `by_model`)는 다음과 같다. 분석가 외 호출이 섞여 있어 참고용이다.

  | 모델 | foundry | sandbox |
  |---|---|---|
  | `gpt-5.6-sol` | 20,075·21,288ms | 21,520·21,227ms |
  | `gpt-5.6-luna` | 14,424·12,714ms | 12,409·12,840ms |

## 다음 검증(전환을 다시 검토할 때)

1. 계산을 강제하는 케이스(예: 월별 시계열 성장률·변동계수를 코드로 구하라는 지시)를 심사 데이터셋에 더한 뒤 같은 2+2회를 다시 돈다.
2. `run_python` 도구 설명에 "표준 라이브러리만 사용 가능"을 넣는다.
3. Sandbox를 첫 `run_python` 호출 때 여는 방식(지연 열기)을 검토한다. 그러면 계산이 없는 실행에서 생성·삭제 약 1.4초(실행당 합계 p95)와 Sandbox 비용이 사라진다.
