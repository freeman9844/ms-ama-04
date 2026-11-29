# KRW 데이터 삭제 런북 (일회성)

KRW 상품을 지운 뒤 Cosmos DB `lending`과 Blob에 남은 KRW 시대 기록을 지운다. **삭제는 되돌릴 수 없다**(백업 없음).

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
- `translations`: 이전 문서 모양이라 모두 지운다.
- Blob: KRW 동의의 `consent-<id>` 컨테이너만 지운다.
- `leases`, `enterprise_memory` DB는 건드리지 않는다.

안전장치:
- 삭제 대상에 USD 흔적(태그, `*_cents` 키, 한국어가 아닌 `language`)이 있는 문서가 하나라도 있으면, 아무것도 지우지 않고 종료 코드 2로 끝난다.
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
