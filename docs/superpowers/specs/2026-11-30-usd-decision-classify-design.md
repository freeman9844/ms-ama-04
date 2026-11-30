# USD 기본 경로에 Decision-1.1 의미 분류 복원 — 설계

## 의도

USD 심사 경로가 기본 경로입니다. 지금은 거래마다 규칙 분류기(`classify-v1`)만 씁니다. 규칙 키워드에 걸리지 않는 적요(평가 `hard_bank`)의 정확도는 22.2%입니다. 분류 모델 Decision-1.1을 이 경로에 다시 넣어 규칙 밖 적요를 분류합니다. 결과는 DSCR 보정과 지출 구성에 반영합니다. 원래 설계(ADR-005)는 `규칙 → Decision → LLM 대체 분류`였고, USD 전환(`d632262`, `a538dc8`) 때 빠졌습니다. 이번 작업은 그 파이프라인을 USD 계약에 맞게 되살립니다.

## 목표

- USD `underwrite`에서 규칙으로 미분류된 거래만 Decision-1.1(`decision-1-1`)에 묻습니다.
- Decision이 판단하지 못했거나(`cannot_tell`), 신뢰도가 0.7 미만이거나, 호출 오류가 나면 `gpt-5.6-luna` 에이전트 `txn-classifier`가 한 번 더 분류합니다. 이 에이전트는 AI 게이트웨이 `gw-txn-classifier`를 거칩니다.
- 분류 기록(`classification`)과 부채 override(`category_overrides`)를 심사 결과에 저장합니다. 그러면 계량(`decision_calls`)과 심사 에이전트(`get_metrics`)가 이 값을 씁니다.
- 분류 suite에 Decision 경로를 추가해 `hard_bank` 개선과 호출 수를 측정합니다.
- 오케스트레이터에 배포하고, 실제 신청으로 확인합니다.
- 문서, 장표, 대본을 갱신합니다.

## 비목표

- 규칙 분류기 키워드를 확장하는 일
- 조기경보·사후 관리 경로에 의미 분류를 적용하는 일(규칙 범주를 그대로 씁니다)
- 새 Azure 리소스 추가. 아래는 모두 이미 있습니다.
  - Cosmos `classifications` 컨테이너
  - `decision-1-1`, `gpt-5.6-luna` 배포
  - APIM `gw-txn-classifier` 구독

## 반목표(이렇게 되면 실패)

- 의미 분류 때문에 승인 쪽으로 기울어지면 안 됩니다. DSCR과 버퍼는 규칙만 쓴 값과 보정한 값 중 낮은 쪽을 씁니다(기존 `_conservative`).
- 분류 실패로 심사가 멈추면 안 됩니다. 예외는 기록만 남기고 규칙 결과로 진행합니다.
- 실명이나 계좌 식별자가 모델이나 캐시에 들어가면 안 됩니다. 적요는 가명 처리와 정규화를 거친 뒤 전송합니다.
- 동의가 끝난 뒤 Foundry 대화가 남으면 안 됩니다. 대체 분류 대화도 `_remember_foundry`에 기록해 삭제 대상에 넣습니다.

## 접근 방식

| 안 | 내용 | 장단점 |
|---|---|---|
| A. Decision만 | 판단하지 못한 적요는 미분류로 둡니다 | 단순하고 에이전트가 늘지 않습니다. 대신 낮은 신뢰도 적요는 그대로 남습니다 |
| **B. Decision + Luna 대체(선택)** | 예전 `semantic-v2` 구조를 USD로 옮깁니다 | ADR-005 원 설계와 같습니다. 에이전트 1개와 Foundry 대화 정리 대상이 늘어납니다 |
| C. LLM만 | Decision을 쓰지 않습니다 | 사용자 요구(Decision-1.1 활용)와 맞지 않아 제외합니다 |

사용자가 B를 골랐습니다.

## 설계

- **`src/agents/txn_classify.py`**: `d632262^`의 `classify_unresolved`, `SemanticClassification`, `LlmFallback`, 캐시 프로토콜, `normalize`를 USD로 옮깁니다.
  - 입력 거래는 `UsdTransaction`이고, 금액 필드는 쓰지 않습니다.
  - `CRITERIA`, `DECISION_INSTRUCTIONS`, `FALLBACK_INSTRUCTIONS`는 미국 마켓플레이스 셀러 기준의 영문으로 바꿉니다.
  - 라벨 집합은 그대로입니다.
  - `PIPELINE_VERSION = "semantic-usd-v1"`로 올립니다. 캐시 키에 들어가므로 예전 항목과 섞이지 않습니다.
- **`src/orchestrator/journey/activities.py`**
  - `Deps`에 `cache`, `classifier_model`(기본 `gpt-5.6-luna`)을 추가합니다.
  - `StoreCache`(Cosmos `classifications`)와 `_semantic`을 복원합니다.
  - USD `underwrite`가 `_semantic` 결과의 overrides와 labels를 `compute_usd_underwriting`에 넘깁니다.
  - `assess_credit`은 이미 `category_overrides`와 `classification.metrics`를 읽습니다.
- **`adapters.py`**
  - `CLASSIFIER_MODEL` 환경 변수와 `StoreCache(store)`를 연결합니다.
  - 게이트웨이 매핑 `txn-classifier`는 이미 있습니다.
- **평가**
  - classify suite에 `decision` 구성을 추가합니다. 규칙 결과에 `classify_unresolved`를 더한 결과를 채점합니다.
  - fake 백엔드(CI)와 live 백엔드(실제 Decision-1.1·Luna)를 둘 다 지원합니다.
  - 기존 규칙만 쓴 지표는 비교용으로 유지합니다.
  - 정답 라벨이 규칙 범주이므로, 의미 라벨을 범주로 바꾸는 매핑을 씁니다. supplier, other_operating 같은 운영비는 `unclassified_out`으로 매핑합니다.
- **테스트**: `d632262^`의 `tests/agents/test_txn_classify.py`를 USD로 옮깁니다. underwrite에 Decision과 대체 분류를 연결하고 실패하면 규칙만 쓰는지 확인하는 오케스트레이터 테스트를 추가합니다.
- **배포**: 배포 창을 연 뒤 오케스트레이터만 배포하고 창을 닫습니다. 그다음 실제 USD 신청 1건으로 `classification.metrics.decision_calls > 0`을 확인합니다.
- **문서**
  - 갱신 대상: ADR-005, ADR-012, `agents.md`, `architecture.md`, `cost-model.md`, `limitations.md`, `evidence.md`, README, 발표 장표, 대본
  - "USD는 Decision을 쓰지 않는다"는 문구를 모두 고칩니다.
  - 에이전트 수가 10개에서 11개로 늘면 숫자도 함께 바꿉니다.

## 구현자에게 맡기는 부분

- `owner_transfer`는 신호로만 셉니다. 운영비에서 빼면 DSCR이 올라가기 때문입니다.
- 입금 미분류 거래(`unclassified_in`)도 질의 대상에 둡니다. 라벨은 지출 그룹에만 쓰입니다.
- 평가 정답 매핑의 세부 규칙
- 계량 단가 반영 여부(`metering.py`는 이미 `decision_calls`를 셉니다)
