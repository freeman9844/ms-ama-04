# KRW 데이터 삭제 런북 (일회성)

KRW 상품을 지운 뒤 Cosmos DB `lending`과 Blob에 남은 KRW 시대 기록을 지운다. **삭제는 되돌릴 수 없다**(백업 없음). 2026-11-29에 이미 실행했으므로(아래 실행 기록) 다시 돌릴 일은 없다. 다시 돌려야 하면 먼저 dry-run 결과를 승인받는다.

> **상태(2026-12-21):** 실행 기록으로만 남긴 문서다. 아래 절차의 Functions 앱 정지·재시작과 Durable 작업 허브 정리(5·8단계, "Durable 정리")는 2026-12-19 Functions·Durable 제거([ADR-014](../adr/ADR-014-servicebus-aca-runtime.md)) 뒤 대상이 없어 그대로 쓸 수 없다. 지금 신청 여정은 Service Bus 워커와 `job-wake`가 처리한다([배포](deploy.md#service-bus--aca-런타임)). `id-ops`는 지금도 있는 사용자 할당 관리 ID 14개 중 하나다.

## 구성

| 항목 | 값 |
|---|---|
| 명령 | `python -m ops.purge_krw --dry-run` 또는 `--execute` (`src/ops/purge_krw.py`) |
| 이미지 | `src/ops/Dockerfile.purge` (빌드 컨텍스트는 저장소 루트) |
| Job | `job-purge-krw` (수동 트리거, `cae-int-amalend` VNet 안, 재시도 0) |
| ID | `id-ops-amalend` (사용자 할당 관리 ID, 키 없음) |
| 환경 변수 | `AZURE_CLIENT_ID`, `COSMOS_ENDPOINT`, `STORAGE_ACCOUNT_URL`(`stdat…` 계정) |

권한:
- dry-run: Cosmos 데이터 판독기(`lending` 범위, 기존), Storage Blob Data Reader(`stdat…` 계정).
- execute: Cosmos 데이터 기여자(`lending` 범위), Storage Blob Data Contributor(`stdat…` 계정). 끝나면 회수한다.

## 판별 규칙

- `applications`·`loans`·`grievances`·`consents`·`alerts`: `USD_V1` 태그가 하나도 없으면 krw, 모두 같으면 usd, 그 밖은 unknown. `applications`·`loans`는 KRW 금액 필드가 있고 센트 필드가 없어야 krw다.
- `alerts`: `cap-` 알림은 항상 남긴다(unknown).
- `classifications`: 적요에 한글이 있으면 krw.
- `deletion_proofs`: KRW 동의의 증명만 krw. 확실하지 않으면 남긴다.
- `translations`: `lang`이 없는 옛 모양만 지운다. `lang`이 있는 지금 사전 번역은 남긴다(2026-12-04 변경. 2026-11-29 실행 때는 컨테이너 전체를 지웠다).
- Blob: KRW 동의의 `consent-<id>` 컨테이너만 지운다.
- `leases`, `enterprise_memory` DB는 건드리지 않는다.

안전장치:
- 삭제 대상에 USD 흔적(태그, `*_cents` 키, 한국어가 아닌 `language`)이 있는 문서나 `lang`·`text`가 있는 번역(지금 모양)이 하나라도 있으면, 아무것도 지우지 않고 종료 코드 2로 끝난다.
- 중간에 실패하거나 중단되면 진행 상황 JSON과 `error`를 출력하고 종료 코드 1로 끝난다. `error.blobs_pending`을 보관한다.
- 순서는 다른 Cosmos 컨테이너 → 동의 Blob → 동의 문서다. 그래서 다시 실행하면 남은 Blob을 다시 찾는다.

## 절차

1. 이미지를 빌드한다. ACR 공용 접근이 꺼져 있으므로 배포 창을 연다.
   ```
   python -m ops window open --acr
   az acr build -r <acr> -t purge-krw:<sha> -f src/ops/Dockerfile.purge .
   python -m ops window close
   ```
2. Job을 만든다(`az containerapp job create`, 이미지 기본 인자가 `--dry-run`이다).
3. dry-run을 실행하고 결과를 기록한다. 특히 `usd` 수를 적어 둔다. unknown이 `cap-` 알림 외에도 있으면 그 정체를 확인한다.
4. 승인을 받는다.
5. 오케스트레이터 Functions 앱을 멈춘다(변경 피드 트리거 포함). Durable 작업 허브에서 KRW 기록의 실행 중·대기 인스턴스를 종료하고 지운다.
6. execute 권한을 부여하고 `--execute`로 실행한다.
7. 다시 dry-run을 실행한다. krw 0건이어야 하고 usd 수는 변하지 않아야 한다.
8. execute 권한을 회수하고 Functions를 다시 시작한다. Job을 지운다.

## 실행 기록

### 2026-11-29 dry-run (`job-purge-krw`, 이미지 `purge-krw:9b9ccbb`)

| 컨테이너 | krw | usd | unknown |
|---|---:|---:|---:|
| applications | 146 | 50 | 0 |
| loans | 12 | 26 | 0 |
| grievances | 0 | 0 | 0 |
| consents | 146 | 102 | 0 |
| alerts | 0 | 97 | 405 |
| classifications | 118 | 0 | 0 |
| deletion_proofs | 12 | 0 | 71 |
| translations | 0 | 0 | 1767 (모두 삭제) |
| Blob `consent-*` | 134 | 102 | 0 |

unknown 확인 결과:
- alerts 405건은 모두 `cap-` 알림이다. 남긴다.
- deletion_proofs 71건은 동의 문서와 신청서가 이미 없는 증명이다. 신청 번호 앞자리는 `smok` 63건, `app-` 7건, `load` 1건이고, 원인은 `expire_now` 69건, `revoke` 2건이다. KRW인지 확정할 수 없으므로 남긴다.

### 2026-11-29 execute

Durable 정리(Functions 실행 중, VNet 안 Job에서 Durable HTTP API 호출):
- 대상은 Cosmos의 KRW 신청·동의 ID와 Durable 입력 표식(신청: `_krw` 있고 `product_version` 없음, 동의 수명주기: `product_version`·`_cents` 없음)이 둘 다 맞는 인스턴스만 골랐다. 어긋나면 중단하게 했다.
- KRW 인스턴스 292개(여정 146, 수명주기 146) 중 실행 중이던 268개를 종료했다(202). 이어서 292개의 기록을 지웠다(200).
- USD 인스턴스(여정 Running 12·Completed 38, 수명주기 Running 102)는 건드리지 않았다.
- Durable 시스템 키는 Job 비밀로 잠시 넣었다가 바로 지웠다. Table 조회에는 `stfn…`의 Storage Table Data Reader를 잠시 썼다.
- `python`이 아니라 `/opt/venv/bin/python`으로 실행해야 한다(이미지에 `python`이 없다).

삭제: Functions를 멈춘 뒤 `--execute`를 실행했다.

| 컨테이너 | 삭제 |
|---|---:|
| applications | 146 |
| loans | 12 |
| consents | 146 |
| classifications | 118 |
| deletion_proofs | 12 |
| translations | 1767 |
| Blob `consent-*` | 134 |

확인 dry-run: krw 0건. usd는 applications 50, loans 26, consents 102, alerts 97, Blob 102로 그대로다. unknown은 `cap-` 알림 405건과 고아 증명 71건만 남았다.

정리: 임시 권한(Cosmos 데이터 기여자, Blob 기여자·판독기, Table 판독기)을 모두 회수했다. Functions를 다시 시작했고 Job을 지웠다. ACR 이미지 `purge-krw:9b9ccbb`는 남겨 두었다.
