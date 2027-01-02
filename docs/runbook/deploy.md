# 배포 (deploy)

코드나 인프라 변경을 Azure에 올리는 사람을 위한 안내입니다. 명령과 옵션은 `src/ops/cli.py`·`src/ops/deploy.py`·`src/ops/window.py` 기준입니다.
대상 환경 값(리소스 그룹, 앱 이름 등)은 `azd env get-values`에서 읽습니다.

## 배포 창

Azure 서비스는 기본적으로 사설 엔드포인트 전용입니다. 이미지 빌드처럼 운영자 PC에서 직접 접근해야 하는 작업은 **배포 창** 동안에만 운영자 공인 IP 하나(`<운영자 공인 IP>/32`)에 접근을 허용하고, 끝나면 닫습니다. [ADR-004](../adr/ADR-004-private-network-deploy-window.md)에 설계 근거가 있고, 상위 설계는 `docs/superpowers/specs/2026-10-31-agentic-cashflow-lending-design.md` §2.2입니다.

| 명령 | 하는 일 |
|------|---------|
| `python -m ops window open [--ip <IP>] [--acr] [--provision]` | `OPERATOR_IP`를 현재 공인 IP(또는 `--ip`)로 정하고 Foundry 계정에 운영자 IP 규칙을 넣습니다. `--acr`이면 `ACR_PUBLIC=true`로 ACR도 열어 `az acr build`가 가능해집니다. `CONSOLE_IP`는 비어 있을 때만 같은 IP로 정합니다(바꾸려면 `ops waf ip-filter on --ip`). 운영자 IP를 넣은 뒤 단계가 실패하면 창이 일부 열린 채일 수 있어, 오류 메시지 끝에 `python -m ops window close` 안내가 붙습니다(자동으로 닫지 않음). |
| `python -m ops window status` | 창 상태와 현재 공인 IP를 보여 줍니다. IP가 허용값과 다르거나 이전 `window close`가 끝나지 않았으면(`닫는 중(close 미완료)`) 경고하고 종료 코드 2로 끝납니다. |
| `python -m ops window close [--provision]` | `OPERATOR_IP=closed`, `ACR_PUBLIC=false`로 되돌립니다. `CONSOLE_IP`는 그대로 둡니다. azd 환경의 `WINDOW_STATE`를 변경 전 `closing`, 성공 뒤 `closed`로 기록하므로 변경이 실패하면 `window status`가 닫힘으로 보이지 않습니다. 그때는 `window close`를 다시 실행합니다. |

- **빠른 경로(기본)**: 최초 프로비저닝과 콘솔 인증서가 끝난 환경(`ACR_NAME`·`AI_ACCOUNT_NAME`·`APPGW_CERT_SECRET_ID` 등이 azd 환경에 있음)에서는 전체 `azd provision` 대신 창이 바꾸는 두 리소스만 Bicep 선언과 같은 값으로 바꿉니다(`src/ops/window.py`의 `apply_window`). Foundry 계정은 `publicNetworkAccess`·`networkAcls`를 PATCH한 뒤 `Succeeded`까지 기다리고, ACR은 `az acr update`를 씁니다. 열 때는 Foundry 계정을 연 뒤 ACR을 열고, 닫을 때는 ACR을 먼저 닫습니다. azd 환경 값도 같이 기록하므로 다음 프로비저닝도 같은 상태를 선언합니다.
- `--provision`을 주거나 위 값이 없으면(첫 배포) 예전처럼 `azd provision`을 돌립니다. 실측(전체 프로비저닝): 열기 3.7분·닫기 3.7분(P5b), 열기 6.6분·닫기 5.4분(P6b) — `docs/runbook/deploy-history.md`의 "실제 배포 기록(P5b…)"과 "실제 실행 기록(P6b…)" 표. 빠른 경로 실측은 deploy-history의 "배포 단축" 절에 있습니다.
- 일부 서비스(Key Vault, Cosmos DB, Storage)는 테넌트 정책 때문에 창을 열어도 운영자 PC에서 접근할 수 없습니다. 그 서비스의 데이터 작업은 VNet 안 Job으로 합니다([deploy-history](deploy-history.md)의 "알려진 제약" 절).

## 구성요소별 배포

영어·USD 전환에는 아래 공통 `all` 순서를 쓰지 않습니다. [USD 전환 승인·소비자 배포·롤백](usd-cutover.md)을 먼저 확인합니다.

`python -m ops deploy <대상>`의 대상은 `src/ops/deploy.py`의 `TARGETS`입니다. 대상을 생략하면 `all`입니다.

| 대상 | 배포하는 것 | 이미지 환경 키 | 필요한 창 |
|------|-------------|----------------|-----------|
| `policy` | 정책 엔진 이미지(`src/policy/Dockerfile`) | `SERVICE_POLICY_IMAGE_NAME` | `window open --acr` |
| `mockapi` | Mock 마이데이터·국세청·PG 이미지(`src/mockapis/Dockerfile`) | `SERVICE_MOCKAPI_IMAGE_NAME` | `window open --acr` |
| `console` | 심사역 콘솔 이미지(`src/console/Dockerfile`) | `SERVICE_CONSOLE_IMAGE_NAME` | `window open --acr` |
| `eval` | 평가·운영 측정 Job 이미지(`src/evals/Dockerfile`). `job-eval`·`job-ops`와 규칙 게시 Job `job-rules`가 함께 씁니다([규칙 저장소](#규칙-저장소blob-worm--app-configuration)) | `SERVICE_EVAL_IMAGE_NAME` | `window open --acr` |
| `runtime` | Service Bus 워커 5개(`wk-journey`·`wk-agent-assemble`·`wk-agent-assess`·`wk-consent`·`wk-monitoring`)와 `job-wake`가 함께 쓰는 이미지(`src/runtime/Dockerfile`) | `SERVICE_RUNTIME_IMAGE_NAME` | `window open --acr` |
| `all` | 위 이미지 5개 | — | `window open --acr` |

- 이미지 대상은 `az acr build`로 이미지를 만든 뒤 azd 환경에 이미지 이름을 기록하고, 대상 앱·Job이 이미 ACR 이미지로 돌고 있으면 `az containerapp [job] update --image`로 이미지만 바꿉니다(수십 초, `eval`은 `job-eval`·`job-ops`·`job-rules` 셋). 자리표시 이미지(첫 배포)이거나 `--provision`을 주면 `azd provision`을 한 번 돌립니다. Bicep도 바꿨다면 `--provision`을 씁니다. ACR 창이 닫혀 있으면 오류로 멈춥니다.
- 2026-12-19 Service Bus 전환 뒤 신청 여정은 `runtime` 이미지가 처리합니다. Functions 앱과 그 zip 배포 대상 `orchestrator`는 T17에서 지웠습니다([남은 리소스 정리](#functions-제거-뒤-남은-리소스-정리)).

### 공통 순서

```powershell
python -m ops window open --acr
python -m ops deploy <대상>
python -m ops window close           # 작업 뒤 반드시 닫기
python -m ops smoke                  # 배포 뒤 확인
```

Service Bus 이벤트까지 보려면 앞에 `python -m ops resume`을, 비용을 줄이려면 끝에 `python -m ops pause`를 붙입니다([operate](operate.md)).

주의:

- 배포 직후 `ops smoke`는 `journey`·`consent` 점검으로 새 코드가 실제 신청 여정을 끝까지 처리하는지 확인합니다. 점검 항목은 [operate](operate.md#smoke)에 있습니다.
- 콘솔이 새 메시지 필드를 보내는 변경(P9의 고객 신청 `source="customer"`처럼)은 메시지를 받는 쪽을 먼저 배포합니다. `ops deploy runtime` 뒤 `ops deploy console`을 합니다. 순서를 바꾸면 그 사이 새 콘솔의 메시지를 이전 워커가 거절할 수 있습니다.
- `usd-v2` 정책 규칙을 올릴 때는 오케스트레이터(`runtime`) → 콘솔 → 모의 API → 정책을 연이어 배포하고, 넷이 모두 끝나기 전에는 USD 신청을 넣지 않으며 `ops smoke`도 그 뒤에 합니다. 새 오케스트레이터는 정책이 모르는 필드를 보내고 옛 오케스트레이터는 `usd-v2` 판정을 거절하므로, 어긋난 동안 들어온 신청은 `policy_unavailable`로 실패합니다.
- 롤백은 오케스트레이터와 정책을 한 쌍으로 함께 되돌립니다.
- 가명 키 권한을 비밀 범위로 좁힌 변경(2026-12-04) 뒤 처음 프로비저닝할 때는, 증분 배포가 옛 볼트 범위 할당을 지우지 않으므로 프로비저닝과 `ops smoke` 성공을 확인한 뒤 `id-orch-*`·`id-console-*`의 볼트 범위 Key Vault Secrets User 할당을 지웁니다. 관리 ID는 `principalName`이 이름이 아니라 GUID로 보일 수 있으므로 `principalId`를 `az identity show --query principalId`와 대조합니다. (`rg-amalend`에서는 2026-12-04에 마쳤고, `id-orch`는 2026-12-20 [워커 ID 분리 뒤 정리](#워커-id-분리-뒤-정리)에서 ID째 지웠습니다. 지금 Bicep으로 새로 만든 환경에는 옛 볼트 범위 할당이 없습니다.)
- 게이트웨이 인증서 권한을 비밀 범위로 좁힌 변경(2026-12-20) 뒤 처음 프로비저닝할 때도 같은 방식으로, smoke와 콘솔 HTTPS 접속을 확인한 뒤 `id-appgw-*`의 볼트 범위 Key Vault Secrets User 할당을 지웁니다. 그다음 게이트웨이를 다시 PUT(`az network application-gateway update -g <rg> -n <게이트웨이>`)해 `provisioningState`가 `Succeeded`인지 보면 비밀 범위 권한만으로 인증서를 읽는 것이 확인됩니다. 실패하면 지운 할당을 다시 만듭니다.
  ```powershell
  $kv = azd env get-value KEYVAULT_NAME
  $scope = az keyvault show -n $kv --query id -o tsv
  az role assignment list --scope $scope --role "Key Vault Secrets User" --query "[].{id:id, principal:principalId}" -o table
  az identity show -g rg-amalend -n id-orch-amalend --query principalId -o tsv   # id-console-amalend도 같은 방법
  az role assignment delete --ids <id-orch·id-console 할당 id>   # id-appgw 할당은 남깁니다
  ```

### 워커 ID 분리 뒤 정리

워커 역할별 관리 ID(2026-12-20, [ADR-014](../adr/ADR-014-servicebus-aca-runtime.md#결정))를 처음 프로비저닝하면 워커 앱·job-wake가 새 ID로 바뀌지만, 증분 배포는 옛 공유 ID `id-orch-<env>`와 그 역할 할당(네임스페이스 범위 Service Bus Sender·Receiver, Cosmos SQL 기여자, Blob, Key Vault 가명 키, Foundry, ACR, Sandbox)을 지우지 않습니다. 새 ID의 RBAC 전파에 몇 분이 걸려 직후 job-wake·워커에 `ServiceBusAuthenticationError`·Cosmos 403이 잠깐 날 수 있습니다. outbox·재전송이 메우므로 기다립니다.

1. `azd provision` 뒤 `python -m ops smoke`가 통과하는지 봅니다(신청 여정·동의 점검이 새 ID로 버스·Cosmos·APIM을 지납니다).
2. 옛 ID의 할당을 지우고 ID를 지웁니다. Cosmos 데이터 평면 할당은 ARM 역할 할당과 따로 있습니다.
   ```powershell
   $orch = az identity show -g rg-amalend -n id-orch-amalend --query principalId -o tsv
   az role assignment list --assignee $orch --all --query "[].id" -o tsv | ForEach-Object { az role assignment delete --ids $_ }
   $cosmos = az cosmosdb list -g rg-amalend --query "[0].name" -o tsv
   az cosmosdb sql role assignment list -g rg-amalend -a $cosmos --query "[?principalId=='$orch'].id" -o tsv |
     ForEach-Object { az cosmosdb sql role assignment delete -g rg-amalend -a $cosmos --role-assignment-id $_ --yes }
   az identity delete -g rg-amalend -n id-orch-amalend
   ```
3. 다시 `python -m ops smoke`로 확인합니다.

### 워커 데이터 평면 권한 분리 뒤 정리

2026-12-24부터 워커의 Cosmos·`stData`·`pseudonym-key`·Foundry·Sandbox 권한은 `infra/worker-data-grants.json` 매트릭스를 따릅니다([ADR-014 개정](../adr/ADR-014-servicebus-aca-runtime.md#2026-12-24-개정-워커-데이터-평면-권한-분리)). 증분 배포는 옛 데이터베이스 범위 Cosmos 할당, `stData` 계정의 Contributor, 키·Foundry·Sandbox 할당을 지우지 않으므로 아래 순서로 지웁니다. 역할 할당을 지울 권한(Owner 또는 User Access Administrator)이 필요합니다. `ops rbac workers`는 로컬의 `infra/worker-data-grants.json`과 비교하므로, **provision한 것과 같은 main 커밋에서** 실행합니다. 다른 커밋에서 돌리면 배포한 할당이 `extra`로 잡혀 지워질 수 있습니다.

1. Bicep과 새 워커 이미지를 함께 배포합니다. 옛 이미지는 시작할 때 가명 키를 읽으므로, 새 이미지 없이 prune하면 키 권한이 빠지는 워커(`agent-assemble`·`consent`)와 `job-wake`가 시작에 실패합니다.
   ```powershell
   python -m ops window open --acr
   python -m ops deploy runtime --provision
   python -m ops window close
   python -m ops smoke
   ```
2. `python -m ops rbac workers status`로 **`missing 0`** 을 확인합니다. 이 시점에는 `extra`가 있어 종료 코드 2가 정상입니다.
3. `python -m ops rbac workers prune`(dry-run) 목록을 검토합니다. 데이터베이스 범위(`dbs/<db>`) Cosmos 할당 6개, `agent-assess`의 Blob Contributor, `agent-assemble`·`consent`·`wake`의 `pseudonym-key`, `agent-assemble`의 Foundry·Sandbox 할당이 보여야 합니다.
4. `python -m ops rbac workers prune --apply`로 지웁니다. **`missing`이 있으면 `--apply`는 아무것도 지우지 않고 없는 할당 목록을 보여 준 뒤 종료 코드 2로 끝납니다.** 좁은 할당이 없는 채로 넓은 할당을 지우면 워커가 403으로 실패하기 때문입니다. 먼저 프로비저닝을 다시 해 `missing 0`을 만듭니다. `--force`는 이 거부를 끄는 비상용 플래그이며, 정상 배포 절차에서는 쓰지 않습니다.
5. `python -m ops rbac workers status`가 `missing 0, extra 0`(종료 코드 0)인지 확인합니다.
6. RBAC 전파를 몇 분 기다린 뒤 `python -m ops smoke`와 드문 경로(동의 철회·삭제 증명, 고충 결정, 26주 재생, 사전 번역)를 돌리고 Cosmos·Key Vault·Blob·Foundry 403을 확인합니다. 권한이 없는 컨테이너는 처음 접근할 때만 실패합니다. 빠진 칸이 있으면 매트릭스에 더해 다시 배포합니다.

### Cosmos 할당 조건부 배포

Cosmos SQL 역할 할당은 계정 잠금 때문에 하나씩 쓰므로 건당 약 25초가 걸립니다. 그래서 `infra/modules/cosmos.bicep`은 할당 목록의 해시를 출력(`COSMOS_GRANTS_HASH`, azd 환경에 자동 저장)하고, 다음 provision에서 해시가 같으면 할당을 건너뜁니다.

- 새 환경(해시 없음), 매트릭스나 주체가 바뀐 경우, 직전 provision이 실패한 경우(azd는 성공한 provision의 출력만 저장)에는 할당을 다시 씁니다. `ops teardown`은 해시를 비웁니다.
- 누가 포털 등에서 할당을 지운 드리프트는 해시로 감지하지 못합니다. `python -m ops rbac workers status`가 `missing`을 보이면 해시를 비우고 다시 provision합니다.

```powershell
azd env set COSMOS_GRANTS_HASH ""
python -m ops window open --provision   # 이어서 window close
```

## AI 게이트웨이 켜기/끄기

모든 LLM 호출을 APIM AI 게이트웨이로 보낼지는 azd 환경 값 `AI_GATEWAY_ROUTING`이 정합니다([ADR-010](../adr/ADR-010-ai-gateway.md)). 에이전트별 연결(`gw-*`)·TPM·Foundry 연결은 Bicep이 선언하고, 앱 설정 `AI_GATEWAY`·`AI_GATEWAY_URL`이 라우팅을 켭니다.

```powershell
azd env set AI_GATEWAY_ROUTING true     # 끄려면 false
azd provision --no-prompt
python -m ops smoke                      # 배포 뒤 확인
```

- APIM(Developer, 내부 VNet 모드)은 처음 만들 때 30–60분이 걸립니다(실측 27분 19초, `docs/runbook/deploy-history.md`의 "AI 게이트웨이(APIM) 도입" 절). 이미 있는 상태에서 라우팅만 켜는 프로비저닝은 약 4분이었습니다.
- 끄면(`false`) Decision-1.1(`decision-1-1`, USD 심사 경로가 규칙 미분류 적요에 호출)을 포함한 모든 LLM 호출이 직접 호출로 돌아갑니다(롤백). 롤백 뒤에도 APIM 리소스와 월 약 $51 고정비는 남습니다. 지우려면 [비용 모델](../cost-model.md#절감-레버)을 봅니다.
- APIM 자체가 비정상이면 `AI_GATEWAY_ROUTING=false` 프로비저닝이 실패할 수 있습니다. 연결 모듈이 여전히 APIM 키(`listSecrets`)를 읽기 때문입니다. 이때는 앱 설정을 직접 바꾸는 빠른 경로를 씁니다(앱은 `AI_GATEWAY == "apim"`일 때만 게이트웨이를 씁니다, `src/agents/gateway.py`).

  ```powershell
  $rg = azd env get-value AZURE_RESOURCE_GROUP
  foreach ($k in 'WK_JOURNEY_APP_NAME','WK_ASSEMBLE_APP_NAME','WK_ASSESS_APP_NAME','WK_CONSENT_APP_NAME','WK_MONITORING_APP_NAME','CONSOLE_APP_NAME') {
    az containerapp update -g $rg -n (azd env get-value $k) --set-env-vars AI_GATEWAY=off
  }
  az containerapp job update -g $rg -n (azd env get-value WAKE_JOB_NAME) --set-env-vars AI_GATEWAY=off
  az containerapp job update -g $rg -n (azd env get-value EVAL_JOB_NAME) --set-env-vars AI_GATEWAY=off
  ```

  `AI_GATEWAY`는 워커 5개·`job-wake`(`infra/resources.bicep`의 `runtimeSettings`), 콘솔, `job-eval`에 들어 있습니다. 2026-12-19 전에는 첫 줄이 Functions 앱(`az functionapp config appsettings set`)이었습니다(이력).

  APIM이 복구되면 `AI_GATEWAY_ROUTING=false`로 다시 프로비저닝합니다. 다음 프로비저닝이 Bicep 값으로 설정을 되돌립니다.
- 429·콘텐츠 차단 동작 확인은 [운영](operate.md#평가eval)의 `ops gateway probe`를 씁니다.

## 송신 통제(EGRESS_MODE)

`snet-apps-int`(콘솔·워커·Job)와 `snet-agents`(Agent Service)의 인터넷 송신을 Azure Firewall Basic의 FQDN 허용 목록으로 묶을지는 azd 환경 값 `EGRESS_MODE`가 정합니다([ADR-016](../adr/ADR-016-agent-egress-firewall.md), [아키텍처](../architecture.md#송신-통제2026-12-29)). 허용 목록은 `infra/modules/egress-firewall.bicep`의 `allowRules`에만 있고, 행을 늘릴 때는 호출 주체와 이유를 ADR-016에 남깁니다.

| 값 | 방화벽·정책·공용 IP 2개 | 두 서브넷 경로 `rt-egress` | catch-all `action` | 용도 |
|---|---|---|---|---|
| `off` | 템플릿에 없음 | 없음 | - | 방화벽을 두지 않는 환경 |
| `standby`(기본) | 있음 | 붙이지 않음 | `Allow` | 첫 배포, 즉시 롤백 지점 |
| `audit` | 있음 | 붙임 | `Allow` | 관찰(목록 밖 호출을 `rcg-catchall` 행으로 기록). **데모 환경 유지 모드** |
| `enforced` | 있음 | 붙임 | `Deny` | 차단. 운영 전 별도 요청으로만 전환 |

데모 환경 `rg-amalend`는 2026-12-29부터 `audit`로 유지합니다. 목록 밖 송신은 막지 않고 `rcg-catchall` 행과 Sev3 경보로만 남깁니다. `enforced`는 데모 기간에 올리지 않고, 운영 전에 별도 요청을 받으면 아래 [enforced 전환](#enforced-전환운영-전-별도-요청) 절차로 올립니다.

### 단계 올리기

방화벽은 만드는 데 10분 넘게 걸리고 VNet PUT은 그보다 먼저 끝나므로, 경로를 같은 프로비저닝에서 붙이면 그동안 송신이 Entra까지 끊깁니다. 그래서 `standby`로 방화벽을 먼저 만들고 다음 프로비저닝에서 경로를 붙입니다.

```powershell
azd env set EGRESS_MODE standby; azd provision --no-prompt   # 방화벽만 생성
python -m ops smoke                                          # "방화벽 확인: 사용 안 함(standby)"
azd env set EGRESS_MODE audit; azd provision --no-prompt     # 경로 연결, 기록만
python -m ops smoke                                          # "방화벽 확인: azfw-<env> 192.168.8.4 (audit)"
python -m ops egress probe                                   # 허용·차단 탐침과 방화벽 로그 대조
python -m ops egress review --hours 24                       # 목록 밖 흐름 검토(밤을 한 번 넘긴 뒤)
```

데모 환경은 여기서 멈춥니다(`audit` 유지).

- `ops egress probe`는 `job-ops`를 `OPS_TASK=egress-probe`로 돌려 `cae-int` 안에서 허용(Entra OIDC 문서)과 차단(`https://example.com/`, `http://example.com/`, `1.1.1.1:53` TCP) 탐침을 실행하고, 같은 시간대 `snet-apps-int` 원본의 `AZFWApplicationRule`·`AZFWNetworkRule` 행과 대조합니다. 레플리카가 보는 자기 IP(`169.254.x`)는 방화벽이 기록하는 노드 IP와 달라 보고용으로만 남깁니다. HTTPS 인증서 검증 실패는 서버 응답을 받은 것이라 도달로 셉니다. 차단은 탐침 결과와 방화벽 행이 둘 다 맞아야 통과로 봅니다(`audit`: 닿음 + `rcg-catchall` Allow, `enforced`: 못 닿음 + Deny). 실패하면 종료 코드 2이고 결과는 `ops/reports/egress-probe-<UTC>/probe.json`에 남습니다. 방화벽 로그는 수 분 늦게 들어와 조회를 몇 번 반복합니다.
- `ops egress review`는 catch-all·Deny 행을 원본 서브넷(`snet-apps-int`·`snet-agents`)·목적지·포트·동작별로 모아 `ops/reports/egress-review-<UTC>/review.json`에 남깁니다(`--hours` 1\~720). `audit` 동안 정당한 호출이 목록 밖에 남아 있지 않은지 이것으로 봅니다. 정당한 호출이면 허용 목록 PR을 냅니다(2026-12-29 `aca-monitoring` 규칙이 이렇게 들어갔습니다).
- `snet-agents`에서는 우리 코드를 실행할 수 없어 차단 탐침이 없습니다. 에이전트 실행 성공과 그 서브넷 원본의 `review` 결과로 대신 확인합니다.
- 경보: `alert-egress-denied`(catch-all·Deny 행 1건 이상, 15분 창, `enforced`는 Sev2·그 밖 Sev3)와 `alert-egress-firewall-health`(`FirewallHealth`, Sev1).

### enforced 전환(운영 전 별도 요청)

데모 기간에는 실행하지 않습니다. 운영 전환(실데이터 투입) 전에 별도 요청을 받으면 이 순서로 올립니다([운영 전환 체크리스트](../limitations.md#운영-전환-체크리스트)).

- 사전 확인: `ops egress review --hours 24` 이상에서 정당한 호출이 `rcg-catchall`에 남지 않아야 합니다. 남았으면 허용 목록 PR을 먼저 병합하고 `audit`에서 다시 봅니다. 플랫폼 노드 교체 때 나오는 저장소(`umsa*.blob.core.windows.net`, `md-hdd-*.blob.storage.azure.net`)는 관찰한 이름만 허용해 두었고 와일드카드로는 열 수 없습니다. 교체 때 새 이름이 나오면 막히므로, `enforced`에서 노드 교체 뒤 앱이 Running으로 돌아오는지 확인하고 안 되면 `audit`로 되돌립니다([ADR-016 남은 위험](../adr/ADR-016-agent-egress-firewall.md#결과)).
- 전환과 탐침:

```powershell
azd env set EGRESS_MODE enforced; azd provision --no-prompt  # 차단
python -m ops smoke                                          # "방화벽 확인: azfw-<env> 192.168.8.4 (enforced)"
python -m ops egress probe                                   # 허용은 닿음 + rcg-allow, 차단 3개는 못 닿음 + Deny
```

- 회귀 관문: `ops smoke`, 합성 신청 1건 결정까지, 콘솔 로그인·신청 상세·`/system`(ARM·Log Analytics 조회), `job-wake` 1회, `job-rules` 상태 조회 1회, Sandbox 생성 1회. 24시간 동안 `alert-egress-denied`(`enforced`에서는 Sev2라 SRE Agent 자동 조사 대상) 발화를 검토합니다.
- 하나라도 실패하면 아래 되돌리기의 `audit`로 돌아갑니다.

### 되돌리기

- 차단이 문제일 때: `azd env set EGRESS_MODE audit` 후 `azd provision --no-prompt`. 경로는 남고 기록만 합니다.
- 경로나 방화벽 자체가 문제일 때: `azd env set EGRESS_MODE standby` 후 `azd provision --no-prompt`. 서브넷이 VNet 안에 인라인으로 정의돼 있어 VNet PUT이 경로 연결을 지우고, 송신이 바로 직접 인터넷으로 돌아갑니다. 방화벽은 남아 다시 붙일 수 있습니다.
- `audit`·`enforced`에서 `FIREWALL_NAME`이 비어 있거나 방화벽이 `Succeeded`가 아니면 `ops smoke`가 smoke Job을 띄우기 전에 실패하고 위 `standby` 명령을 안내합니다. 방화벽을 할당 해제하면 두 서브넷 송신이 모두 끊기므로, 앱이 도는 동안에는 방화벽을 멈추지 않습니다.

### `off` 뒤 남은 리소스 정리

`off`는 방화벽 모듈을 템플릿에서 빼지만 증분 배포라 리소스를 지우지 않습니다. `off`로 프로비저닝해 서브넷에서 경로 연결이 빠진 것을 확인한 뒤 손으로 지웁니다. 방화벽 서브넷 두 개는 VNet에 늘 남습니다(빈 서브넷은 비용 없음).

```powershell
$rg = azd env get-value AZURE_RESOURCE_GROUP; $env_ = azd env get-value AZURE_ENV_NAME
az network vnet subnet list -g $rg --vnet-name (az network vnet list -g $rg --query "[0].name" -o tsv) --query "[?routeTable].name" -o tsv   # 비어 있어야 함
az resource delete -g $rg -n "azfw-$env_" --resource-type Microsoft.Network/azureFirewalls
az resource delete -g $rg -n "afwp-$env_" --resource-type Microsoft.Network/firewallPolicies
az resource delete -g $rg -n "pip-azfw-$env_" --resource-type Microsoft.Network/publicIPAddresses
az resource delete -g $rg -n "pip-azfw-mgmt-$env_" --resource-type Microsoft.Network/publicIPAddresses
az resource delete -g $rg -n rt-egress --resource-type Microsoft.Network/routeTables
az resource delete -g $rg -n alert-egress-denied --resource-type Microsoft.Insights/scheduledQueryRules
az resource delete -g $rg -n alert-egress-firewall-health --resource-type Microsoft.Insights/metricAlerts
```

방화벽 진단 설정(`to-law`)은 방화벽과 함께 지워집니다. 방화벽을 먼저 지워야 정책과 공용 IP를 지울 수 있습니다.

## 운영자 IP가 바뀔 때

운영자 PC의 공인 IP가 연결마다 바뀌면(관측: 서로 다른 /24 대역 두 개) `ops window open`으로 허용한 IP와 달라져 Foundry 계정 접근이 403이 되고, 콘솔은 App Gateway WAF가 403으로 막습니다. 콘솔에는 ingress 규칙이 없고 WAF 사용자 지정 규칙 `allowOperatorOnly`가 접근을 정합니다([ADR-011](../adr/ADR-011-appgw-waf-entry.md)). Foundry는 `ops window open --ip <새 IP>`로 다시 열고, 콘솔은 아래 WAF 규칙을 씁니다.

### 콘솔: WAF 운영자 IP 규칙

- 평상시: `python -m ops waf ip-filter on --ip <새 IP>`가 `CONSOLE_IP`를 새 IP로 갱신하고 프로비저닝으로 WAF 규칙에 반영합니다(`--ip`를 빼면 현재 공인 IP). `window open`은 `CONSOLE_IP`가 비어 있을 때만 정합니다.
- 임시로 IP를 하나 더 허용할 때: WAF 규칙은 "운영자 IP가 아니면 차단"이라 부정 조건(`--negate true`)으로 구성돼 있고 조건은 AND로 묶입니다. 부정 조건을 하나 더 붙이면 "둘 다 아니면 차단", 곧 허용 목록이 됩니다.

```powershell
az network application-gateway waf-policy custom-rule match-condition add `
  -g rg-amalend --policy-name waf-amalend --name allowOperatorOnly `
  --match-variables RemoteAddr --operator IPMatch --values <추가 IP>/32 --negate true
```

- 다음 프로비저닝(`window open|close --provision`, `deploy ... --provision`, `waf ip-filter on`, 그냥 `azd provision` 등)이 Bicep 정의로 되돌려 임시 조건이 사라집니다. `infra/modules/appgw.bicep`의 `allowedIp`는 IP 하나(`CONSOLE_IP`)만 받으므로 허용 목록은 그 IP 하나로 돌아갑니다. 사라지면 다시 추가하거나 `waf ip-filter on --ip`로 `CONSOLE_IP`를 바꿉니다.
- 403이 WAF 때문인지는 Log Analytics의 `AGWFirewallLogs`로 확인합니다.

### 콘솔: 테스트 기간에 IP 규칙 끄기

IP가 자주 바뀌는 테스트 기간에는 IP 규칙 대신 데모 로그인 비밀번호로 콘솔 진입을 막을 수 있습니다([ADR-011](../adr/ADR-011-appgw-waf-entry.md)의 "테스트 기간 예외"). 관리 규칙(DRS 2.2·Bot Manager 1.1·HTTP DDoS 1.0, Prevention)은 그대로입니다. 콘솔이 데모 모드(`CONSOLE_AUTH_ENABLED=false`)일 때만 씁니다.

| 명령 | 하는 일 |
|------|---------|
| `python -m ops waf ip-filter off` | `CONSOLE_DEMO_PASSWORD`가 없으면 20자 비밀번호를 만들고, 콘솔에 아직 없으면 규칙이 켜진 채로 프로비저닝해 컨테이너 비밀로 넣습니다. 그다음 `allowOperatorOnly`를 `Disabled`로 바꾸고 `WAF_IP_FILTER=false`를 기록합니다. 로그인 아이디와 비밀번호를 출력합니다. |
| `python -m ops waf ip-filter on [--ip <IP>]` | `CONSOLE_IP`를 `--ip`(기본: 현재 공인 IP)로, `WAF_IP_FILTER=true`로 정하고 프로비저닝합니다. 비밀번호는 그대로 남아 이중으로 막습니다. |
| `python -m ops waf ip-filter status` | 규칙 상태(`Enabled`/`Disabled`)·허용 IP·비밀번호 설정 여부를 보여 줍니다. |

- 비밀번호 다시 보기: `azd env get-value CONSOLE_DEMO_PASSWORD`. 바꾸려면 `azd env set CONSOLE_DEMO_PASSWORD <새 값>` 뒤 `ops deploy console --provision`처럼 프로비저닝합니다.
- 비밀번호가 설정되면 로그인 화면에 비밀번호를 미리 채우지 않고, 값이 정확히 같아야 들어옵니다(`src/console/app.py`의 `/login`).
- 로그인 폼은 CSRF 토큰(이중 제출 쿠키 `ama_login_csrf` + 폼 토큰, 1시간)을 확인하므로 토큰 없는 `POST /login`은 403입니다. 로그아웃은 `POST /logout`만 받습니다(`GET`은 405). 같은 클라이언트가 10분 안에 10번 틀리면 그동안 429로 막습니다(`src/console/auth.py`). App Gateway가 `X-Forwarded-For`를 자신이 본 클라이언트 주소로 덮어쓰므로(`infra/modules/appgw.bicep`) 헤더 위조로 제한을 피할 수 없습니다(2026-12-20, PR #146).
- `WAF_IP_FILTER=false`는 azd 환경에 남으므로 이후 프로비저닝도 규칙을 끈 채로 둡니다. 구축이 끝나면 반드시 `waf ip-filter on`으로 되돌립니다.

### 프로비저닝하는 명령

`src/ops`에서 `azd provision`을 실행하는 명령은 다음뿐입니다(`provision()` 호출 위치).

- `ops window open`, `ops window close` — `--provision`을 주거나 첫 배포일 때만. 빠른 경로는 Foundry·ACR만 바꾸며, 콘솔 인증서가 새로 생기면 한 번 프로비저닝합니다(`src/ops/window.py`).
- `ops pause`, `ops resume` (`src/ops/lifecycle.py`)
- `ops deploy policy|mockapi|console|eval|runtime|all` — `--provision`이거나 대상이 아직 자리표시 이미지일 때만(`src/ops/deploy.py`의 `deploy_images`).
- `ops waf ip-filter on`, 그리고 콘솔에 비밀번호를 처음 넣는 `ops waf ip-filter off` (`src/ops/console_access.py`)

`ops smoke`, `ops fault`는 프로비저닝하지 않습니다. 다만 `ops smoke`는 App Gateway가 `Stopped`이면 `az network application-gateway start`로 다시 켭니다(아래 "App Gateway 야간 정지").

Bicep이 WAF 정책(`infra/modules/appgw.bicep`)을 선언하므로, 프로비저닝 뒤에는 임시 WAF 조건이 사라질 수 있습니다. 그래서 **창을 연 뒤, 프로비저닝하는 마지막 명령 뒤에** 임시 조건을 넣습니다.

### 출구 IP가 여러 개로 바뀔 때

회사 NAT처럼 출구 IP가 하루에 여러 번 바뀌면(2026-11-03 리허설에서 4개 관측) 콘솔 WAF 규칙에 `<추가 IP>/32` 조건을 하나씩 더합니다(위 "콘솔: WAF 운영자 IP 규칙"). 프로비저닝을 다시 했다면 조건을 다시 추가합니다.

### App Service 출구 IP가 다를 때

옛 Functions 앱의 접근 제한 규칙(`operator-alt*`)과 App Service 출구 IP 찾기 절차는 Functions를 지우며 없앴습니다. 당시 기록은 [deploy-history](deploy-history.md)에 있습니다.

### App Gateway 야간 정지

콘솔 관문 App Gateway(`APPGW_NAME`)는 테넌트 비용 자동화가 매일 밤 멈춥니다(2026-12-01 확인, `src/ops/console_access.py`의 `ensure_gateway_running`). 멈춰 있으면 콘솔 URL이 응답하지 않습니다. IP 규칙과는 상관없으므로 WAF를 바꾸지 말고 `python -m ops smoke`를 돌립니다. smoke가 VNet 점검 Job 뒤 게이트웨이를 시작하고("App Gateway가 멈춰 있어 다시 시작했습니다." 출력, 약 6분) 콘솔 관문까지 확인합니다. 직접 켜려면 `az network application-gateway start -g <rg> -n <게이트웨이>`입니다.

2026-12-20부터는 데모 사이 대기 비용을 줄이려고 운영자도 게이트웨이를 멈춰 둡니다(`az network application-gateway stop`). 데모 전에 `ops smoke`로 켜고, 끝나면 다시 멈춥니다([배포 기록](deploy-history.md#2026-12-20-고정비-산출-방식-변경app-gateway-정지pr-150-91973468)).

## Service Bus + ACA 런타임

2026-12-19 08:51(KST)부터 신청 여정·동의·사후 감시는 Durable Functions가 아니라 Service Bus 큐·토픽과 Container Apps 워커가 처리합니다([ADR-014](../adr/ADR-014-servicebus-aca-runtime.md), [아키텍처](../architecture.md#상태-그래프)). 워커 5개와 1분 cron Job `job-wake`는 한 이미지(`src/runtime/Dockerfile`)를 인자로 나눠 씁니다. Functions 앱과 Functions·Durable·Storage 큐 코드·Bicep은 T17에서 지웠습니다. Azure에 남은 리소스는 [아래](#functions-제거-뒤-남은-리소스-정리)처럼 따로 지웁니다.

### 워커 배포

```powershell
python -m ops window open --acr
python -m ops deploy runtime       # 워커 5개 + job-wake 이미지만 교체
python -m ops window close
python -m ops smoke                # 34/34, servicebus 점검 포함
```

- Bicep(KEDA 규칙·`maxReplicas` 등)을 바꿨다면 `--provision`을 붙입니다. 첫 프로비저닝에서 워커는 자리표시 이미지로 만들어지므로 처음 한 번은 프로비저닝이 같이 돕니다.
- 워커 설정(`TRANSLATION_TARGETS`, `ANALYST_CODE_RUNTIME` 등)은 `infra/resources.bicep`이 선언하므로 Bicep을 고친 뒤 `--provision`으로 반영합니다. 분석가 계산 런타임은 `foundry`로 고정이고, `sandbox`는 평가 Job에서 `python -m ops eval --code-runtime sandbox`로 비교할 때만 씁니다.
- 워커 5개와 `job-wake`는 역할별 관리 ID(`id-wk-journey`·`id-wk-assemble`·`id-wk-assess`·`id-wk-consent`·`id-wk-monitoring`·`id-wake`, `infra/modules/identities.bicep`)를 쓰고, Service Bus 권한은 네임스페이스가 아니라 쓰는 큐·토픽·구독에만 있습니다(`infra/resources.bicep`의 `workerBusGrants`, 2026-12-20). 코드에 새 발행 대상(큐·토픽)이나 수신 엔터티를 더하면 `workerBusGrants`에도 넣고 `--provision`으로 배포합니다. 빠뜨리면 그 워커의 해당 송수신만 Service Bus 권한 오류로 실패합니다. 수신 쪽은 `src/runtime/worker.py`의 `ROLES`와 맞는지 `tests/infra/test_workers.py`가 확인합니다. 라이브 사용자 할당 관리 ID는 14개이고(SRE Agent ID 제외, 2026-12-22 규칙 저장소 배포 뒤에는 `id-rules`가 더해져 15개), 네임스페이스 범위 권한은 Sender 4개(`id-apps`·`id-smoke`·`id-console`·`id-ops`)와 자동 확장용 Owner 1개(`id-keda`)뿐입니다. 데이터 평면 권한은 `infra/worker-data-grants.json` 매트릭스로 줍니다(2026-12-24, [정리 절차](#워커-데이터-평면-권한-분리-뒤-정리)). 워커 코드가 새 컨테이너·권한을 쓰면 매트릭스에도 넣고 `--provision`으로 배포합니다.

### 전환(cutover) — 한 번만, 2026-12-19 완료

2026-12-19에 `python -m ops cutover`로 한 번 전환했습니다. 실행 중인 Durable 인스턴스를 종료하고, Functions 앱을 멈춘 뒤, VNet 안 `job-wake cutover`가 Durable 시기 문서에 새 상태 필드(`applications` 문서의 `run`, `consents` 문서의 `lifecycle`)를 채웠습니다. 실측: dry-run 08:50, 전환 08:51(155초), Durable 349/349 종료, 동의 349건 이전, 심사역 0·재시작 0·충돌 0. 직후 smoke 34/34([실행 기록](deploy-history.md)).

전환 명령(`ops cutover`, `job-wake cutover`)은 T17에서 Functions와 함께 지웠습니다.

### pause·resume

- `python -m ops pause`는 먼저 큐·구독의 DLQ(배달 못 한 메시지)를 봅니다. 하나라도 있으면 플래그를 바꾸기 전에 "pause 거부: 배달 못 한 메시지(DLQ) …"로 멈춥니다. DLQ에는 콘솔 결정이 있을 수 있으니 확인·처리한 뒤 다시 실행하고, 버려도 되면 `--discard-dlq`를 붙입니다(네임스페이스와 함께 지워짐). 그다음 `SERVICEBUS_DRAINING=true`로 프로비저닝해 콘솔·운영·smoke 쪽 생산자를 멈추고, 큐·구독이 0이 되고 outbox 대기가 0이 될 때까지 기다립니다(VNet 안 `job-wake outbox-pending`. 실행이 성공해도 로그에 `OUTBOX_PENDING 0`이 없으면 결과를 모르는 것으로 보고 거부). 이어서 `SERVICEBUS_FENCED=true`로 프로비저닝해 job-wake도 버스 없이 돌게 하고(펜스, 판정 R22), 펜스 전에 시작한 job-wake 실행이 끝나기를 기다린 뒤 큐·구독이 0인지 다시 확인합니다. 펜스 뒤 동의 철회·타이머는 Cosmos outbox에 남고 resume 뒤 첫 job-wake가 보냅니다. 마지막으로 Private Endpoint와 네임스페이스를 지우고 `SERVICEBUS_ENABLED`·`DRAINING`·`FENCED=false`로 다시 프로비저닝합니다. 실측 1,856초(펜스 포함, provision 3번, 2026-12-19 `4e6e154`), 1,726초(2026-12-24 `2c53c07b`). 펜스 전 구현은 907초였습니다. 15분 안에 비지 않거나 펜스 뒤 10분 안에 큐가 다시 비지 않거나 확인이 실패하면 "pause 거부: …"로 멈추고 `SERVICEBUS_DRAINING`·`SERVICEBUS_FENCED=false`로 되돌립니다. azd 환경에 `WAKE_JOB_NAME`·`LOG_ANALYTICS_CUSTOMER_ID`가 있어야 합니다.
- `python -m ops resume`은 `SERVICEBUS_ENABLED=true`·`SERVICEBUS_DRAINING=false`·`SERVICEBUS_FENCED=false`로 프로비저닝합니다. 첫 job-wake가 pause 동안 outbox에 남은 철회·타이머를 보냅니다. 실측 466초·444초(2026-12-19), 468초(2026-12-24). 직후 1\~2분 job-wake에 `ServiceBusConnectionError`·`ServiceBusAuthenticationError`가 날 수 있습니다. 문서가 남아 다음 주기에 다시 보내므로 기다립니다([문제 해결](troubleshooting.md#service-bus--aca-런타임)).
- 삭제 전에 Ctrl+C로 끊으면 `SERVICEBUS_DRAINING`·`SERVICEBUS_FENCED=false`로 되돌리고 "중단됨(Ctrl+C)"으로 알립니다. 되돌리기도 실패하면 그 사실과 함께 `python -m ops resume`을 안내합니다. 삭제 단계에서 실패하거나 끊기면 "pause 삭제 단계 실패 …"로 알리고 DRAINING·FENCED를 그대로 둡니다(펜스를 풀면 job-wake가 지워지는 네임스페이스로 보냄). `python -m ops pause`를 다시 실행하면 처음부터 다시 비우고 지우며, 버스를 되살리려면 `python -m ops resume`을 합니다.
- **맨 `azd provision`을 쓰지 않습니다.** `ops pause`·`resume`·`window`·`deploy`는 `ops.azdenv.provision`을 거치며, 이것이 옛 `consent` 토픽을 지웁니다(`src/ops/azdenv.py`). 맨 `azd provision`은 이 정리를 건너뜁니다. 이 정리는 남은 메시지를 확인하지 않습니다.
- **resume 직후 콘솔을 다시 배포합니다.** 전환 전후로 콘솔 새 리비전이 `KeyError: 'QUEUE_ENDPOINT'`로 뜨지 못한 일이 있었고(2026-12-19 08:22\~08:45 KST), `python -m ops deploy console` 뒤 사라졌습니다. resume·프로비저닝 뒤 콘솔이 응답하지 않으면 창을 열고 콘솔을 배포합니다.

### 되돌리기(rollback)

Durable로 되돌리는 길은 T17에서 없앴습니다. Functions 앱 선언·코드와 Storage 큐가 없으므로, 되돌려야 하면 T17 직전 커밋 `4e6e154`의 코드·Bicep으로 Functions를 다시 만들고 배포해야 합니다. 이 절차는 리허설하지 않았습니다.

워커 이미지에 문제가 있으면 이전 커밋에서 `python -m ops deploy runtime`으로 이전 이미지를 다시 올립니다.

### Functions 제거 뒤 남은 리소스 정리

`azd provision`은 증분 배포라 Bicep에서 뺀 리소스를 Azure에서 지우지 않습니다. T17 뒤 처음 프로비저닝하고 `ops smoke`가 통과하면 아래 리소스를 직접 지웁니다. `<sfx>`는 리소스 이름 접미사(예: `stfn<sfx>`), `<rg>`는 `AZURE_RESOURCE_GROUP`입니다. Storage 데이터 평면은 운영자 PC에서 닿지 않으므로 큐·테이블·컨테이너는 ARM(관리 평면)으로 지웁니다. 2026-12-19에 실행했습니다([실행 기록](deploy-history.md)).

| 리소스 | 종류 |
|--------|------|
| `func-<sfx>`와 그 Private Endpoint `pe-func-<sfx>-sites` | `Microsoft.Web/sites`, `Microsoft.Network/privateEndpoints` |
| `plan-<환경 이름>`(Flex Consumption `FC1`) | `Microsoft.Web/serverfarms` |
| `stfn<sfx>`의 Storage 큐 8개(`applications-start`, `officer-decisions`, `monitoring-replay`, `restructure-decisions`, `consent-lifecycle`, `consent-commands`, `grievances`, `grievance-decisions`)와 Durable 작업 허브(`lending`으로 시작하는 큐·테이블·컨테이너), `deploymentpackage`·`azure-webjobs-*` 컨테이너 | `Microsoft.Storage/storageAccounts/queueServices/queues`, `.../tableServices/tables`, `.../blobServices/containers` |
| `stfn<sfx>` 범위 역할 할당: `id-orch`의 Storage Blob Data Owner·Queue Data Contributor·Table Data Contributor, `id-smoke`·`id-console`·`id-ops`의 Queue Data Message Sender | `Microsoft.Authorization/roleAssignments` |
| `pe-stfn<sfx>-queue`, `pe-stfn<sfx>-table` | `Microsoft.Network/privateEndpoints` |
| Cosmos 컨테이너 `leases`(옛 변경 피드 트리거 리스) | `Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers` |
| `privatelink.queue.core.windows.net`, `privatelink.table.core.windows.net`, `privatelink.azurewebsites.net`와 각 VNet 링크 `link-vnet` | `Microsoft.Network/privateDnsZones`, `.../virtualNetworkLinks` |
| 경보 `alert-function-failures`(옛 `func-*` 실패 경보, `alert-runtime-exceptions`로 바뀜) | `Microsoft.Insights/scheduledQueryRules` |

```powershell
$rg = '<rg>'; $st = 'stfn<sfx>'
az functionapp delete -g $rg -n func-<sfx>
az network private-endpoint delete -g $rg -n pe-func-<sfx>-sites
az functionapp plan delete -g $rg -n plan-<환경 이름> --yes
az network private-endpoint delete -g $rg -n pe-$st-queue
az network private-endpoint delete -g $rg -n pe-$st-table

# 큐·테이블·컨테이너(관리 평면). 목록을 먼저 보고 consent-authority 컨테이너는 남깁니다.
$sa = az storage account show -g $rg -n $st --query id -o tsv
az rest --method get --url "https://management.azure.com$sa/queueServices/default/queues?api-version=2023-05-01" --query "value[].name"
az rest --method get --url "https://management.azure.com$sa/tableServices/default/tables?api-version=2023-05-01" --query "value[].name"
az storage container-rm list --storage-account $st --query "[].name"
az rest --method delete --url "https://management.azure.com$sa/queueServices/default/queues/<큐>?api-version=2023-05-01"
az rest --method delete --url "https://management.azure.com$sa/tableServices/default/tables/<테이블>?api-version=2023-05-01"
az storage container-rm delete --storage-account $st -n <컨테이너> --yes

# stfn 범위 역할 할당. 남길 것은 mockapi의 consent-authority 컨테이너 범위 할당뿐입니다.
az role assignment list --scope $sa --query "[].{id:id, role:roleDefinitionName, principal:principalId}" -o table
az role assignment delete --ids <할당 id>

az cosmosdb sql container delete -g $rg -a cosmos-<sfx> -d <COSMOS_DATABASE> -n leases --yes

foreach ($z in 'privatelink.queue.core.windows.net', 'privatelink.table.core.windows.net', 'privatelink.azurewebsites.net') {
  az network private-dns link vnet delete -g $rg -z $z -n link-vnet --yes
  az network private-dns zone delete -g $rg -n $z --yes
}

az resource delete -g $rg -n alert-function-failures --resource-type Microsoft.Insights/scheduledQueryRules
```

- `stfn<sfx>` 계정 자체는 남깁니다. 모의 제공기관 원장 컨테이너 `consent-authority`가 있습니다.
- `snet-functions`는 2026-12-20에 Bicep(`infra/modules/network.bicep`)에서 뺐습니다. VNet PUT이 서브넷을 지우지만 증분 배포는 `nsg-functions`를 지우지 않으므로 그 provision 뒤 `az network nsg delete -g $rg -n nsg-functions`로 지웁니다. Function 앱을 지우기 전에 서브넷을 빼면 VNet 갱신이 서브넷 사용 중으로 실패하므로 순서를 지킵니다.
- App Insights는 워커가 계속 씁니다. 옛 공유 워커 ID `id-orch`는 아래 [워커 ID 분리 뒤 정리](#워커-id-분리-뒤-정리)에서 지웁니다.

### Sandbox 격리 확인

`python -m ops sandbox probe`는 분석가 Sandbox(ACA Sandboxes, preview)의 격리를 확인합니다. egress Deny sandbox에서 인터넷·VNet 사설 IP·IMDS가 막히는지 보고 Allow 대조군과 비교하며, 결과는 `ops/reports/sandbox-probe-<UTC>/`에 남깁니다. 2026-12-19 실측(`ops/reports/sandbox-probe-20261219080207`)은 비-HTTP TCP까지 통과했지만 포트 80 HTTP는 프록시가 가로채 403을 돌려주고, 사설 엔드포인트·IMDS 탐침은 양성 대조가 없습니다. Sandbox 그룹은 우리 VNet에 붙지 않습니다. 환경 연결은 Express 환경만 받는데 `cae-int`는 Consumption 환경이라 `AdcEnvironmentNotExpress`로 거부됐습니다(설계와 다른 점, [ADR-014](../adr/ADR-014-servicebus-aca-runtime.md), [한계](../limitations.md#service-bus--aca-런타임-전환2026-12-19)).

## 규칙 저장소(Blob WORM + App Configuration)

신용 정책 규칙셋(`src/policy/rulesets/usd-v*.yaml`)은 게시 Job이 Blob WORM `rulesets`(저장소 계정 `strul<sfx>`)에 올리고 App Configuration `appcs-<sfx>`의 포인터가 현행 버전을 가리킵니다. 구조는 [아키텍처](../architecture.md#규칙-저장소2026-12-22), 결정은 [ADR-003](../adr/ADR-003-deterministic-policy.md#2026-12-22-개정-규칙-저장소-분리)에 있습니다. azd 환경 스위치는 둘이고 모두 기본값이 `false`입니다.

| 스위치 | 뜻 |
|---|---|
| `RULES_STORE_ENABLED` | 앱(ca-policy·ca-console·job-eval)에 `RULES_APPCONFIG_ENDPOINT`·`RULES_BLOB_CONTAINER_URL`을 넣어 저장소에서 읽게 합니다. 꺼져 있으면 동봉 YAML을 씁니다(`rules_source=bundled`). 저장소 계정·App Configuration·`id-rules`·`job-rules`·PE·DNS 영역은 이 스위치와 관계없이 항상 만들어, 켜기 전에 첫 게시를 할 수 있습니다 |
| `RULES_WORM_LOCKED` | WORM 보존 정책을 잠근 뒤에 켭니다. 켜면 Bicep이 보존 정책 리소스를 더는 관리하지 않아 다음 provision이 잠긴 정책을 건드리지 않습니다(아래) |

### 새 규칙 버전 게시

1. PR에 규칙 YAML, `src/policy/rulesets/published.json`의 해시, 평가 기대치(`UW_EXPECTED`)를 함께 올리고 머지합니다.
2. `python -m ops window open --acr` → `python -m ops deploy eval`(게시 Job과 평가가 쓰는 eval 이미지에 새 YAML이 들어 있어야 합니다) → `python -m ops window close`.
3. `python -m ops rules publish <version> [--current <product_version>]`. 예: `usd-v3 --current usd-v1`은 상품 버전 `usd-v1`의 현행 규칙을 `usd-v3`로 바꿉니다. `--current`를 생략하면 Blob과 카탈로그 키만 올리고 현행 포인터는 건드리지 않습니다.
4. 정책·콘솔·런타임은 재배포하지 않습니다. 60초(`RULES_REFRESH_S`) 안에 포인터 변경이 반영됩니다.
5. `python -m ops rules status`에서 `drift`가 없고(카탈로그와 `published.json` 해시 비교) Blob·포인터 목록에 새 버전이 보이는지, `/healthz`의 `rules_version`이 바뀌었는지 확인합니다.

게시 전 사전 점검은 추적 중인 변경이 없고(추적하지 않는 파일은 무시), HEAD가 `origin/main` 안에 있으며, 로컬 YAML 해시가 `published.json`과 같을 때만 통과합니다. 통과하지 못하면 Job을 시작하지 않습니다. Job은 `RULESRESULT {json}` 한 줄로 결과를 출력하고 같은 버전·같은 해시를 다시 게시해도 멱등입니다. 같은 버전에 다른 내용을 올리면 WORM(`If-None-Match: *`)이 거부하므로 버전을 올립니다. 게시 권한은 코드 배포 권한(ACR push + Container Apps 갱신)과 같고 `id-rules`만 쓰기 권한을 가집니다.

### 최초 전환(라이브 `rg-amalend`)

순서를 지킵니다. 저장소가 켜지기 전에 정책·콘솔·eval이 새 코드(저장소 읽기)로 돌아야 하고, 켜기 전에 두 버전이 게시돼 있어야 합니다.

1. 이미지를 `runtime` → `console` → `policy` → `eval` 순으로 배포합니다(`window open --acr` … `window close`). 이 시점에는 저장소 설정이 없어 새 코드도 동봉 YAML로 동작합니다(`RULES_STORE_ENABLED=false`).
2. `ops deploy --provision`(또는 `azd provision`)으로 새 리소스·권한·`job-rules`를 만듭니다. 앱은 계속 동봉 모드입니다.
3. 두 버전을 게시합니다. 순서가 중요합니다(`usd-v2`가 `usd-v1` 상품 버전의 현행이 됩니다).
   ```powershell
   python -m ops rules publish usd-v1
   python -m ops rules publish usd-v2 --current usd-v1
   ```
4. `azd env set RULES_STORE_ENABLED true` 뒤 `azd provision`합니다. policy·콘솔·job-eval이 Azure 모드로 재시작합니다.
5. 스모크: 세 앱의 `/healthz`에서 `rules_source=azure`·`rules_stale=false`·`rules_version=usd-v2`, 콘솔 신호등과 판정 설명, `python -m ops smoke`(정책 `/healthz`의 `rules_source`가 기대값과 같은지 확인), 테스트 신청 한 건이 `awaiting_officer`에 도달, `python -m ops rules status`에 해시 불일치(drift)가 없는지 봅니다.
6. (선택) WORM 덮어쓰기 거부 시연: 게시된 Blob과 같은 이름으로 다시 올리면 불변 정책이 거부합니다.

teardown 뒤 환경을 다시 만들면 `RULES_STORE_ENABLED`는 `false`로 시작하고 저장소는 비어 있습니다. 위 3\~4단계를 다시 밟아 켭니다(빈 저장소를 Azure 모드로 읽으면 모든 신청이 막힙니다).

### 규칙을 읽지 못할 때

- `rules_unavailable`(policy 503): 신규 신청은 오케스트레이터가 fail-closed로 `awaiting_officer`에 보냅니다. App Configuration·Blob의 PE·DNS(`privatelink.azconfig.io`·blob)와 `id-apps` 읽기 역할을 확인합니다.
- `rules_stale=true`: 마지막 정상본으로 계속 판정하지만 포인터·Blob을 새로 읽지 못하는 중입니다. 마지막 정상 확인 뒤 15분(`RULES_MAX_STALE_S`)이 지나면 503 `rules_unavailable`로 닫힙니다. 같은 확인을 하고, App Configuration Developer SKU는 SLA가 없고 시간당 약 6,000건 요청 한도가 있다는 점을 기억합니다.
- 해시 불일치(`rules integrity check failed` 로그): 저장소 내용이 카탈로그와 다릅니다. 임의로 고치지 말고 `ops rules status`의 포인터·카탈로그로 어느 버전인지 보고(Blob 본문 해시는 비교하지 않습니다) 새 버전으로 다시 게시합니다.

### WORM 잠금

WORM은 처음에 **unlocked**(시간 기반 보존 1,825일)로 둡니다. 잠그면 되돌릴 수 없으므로, 승인된 운영 전환 때만 합니다.

```powershell
$acct = azd env get-value RULES_STORE_NAME
$rg = azd env get-value AZURE_RESOURCE_GROUP
$etag = az storage container immutability-policy show --account-name $acct --container-name rulesets -g $rg --query etag -o tsv
az storage container immutability-policy lock --account-name $acct --container-name rulesets -g $rg --if-match $etag
azd env set RULES_WORM_LOCKED true
```

- 잠근 직후 `azd env set RULES_WORM_LOCKED true`로 Bicep이 보존 정책 관리를 멈추게 합니다(잠긴 정책은 기간 연장만 되므로 템플릿이 건드리면 안 됩니다). **잠근 뒤에는 `false`로 되돌리지 않습니다.**
- 잠긴 정책은 보존 기간(1,825일) 동안 단축·삭제할 수 없고, 보존이 끝나기 전에는 규칙 계정과 리소스 그룹을 지울 수 없습니다. 환경을 계속 쓸 계획이 없는 동안에는 잠그지 않습니다.

### 철거(teardown)

`python -m ops teardown`은 unlocked WORM이면 먼저 컨테이너 보존 정책을 지우고(`immutability-policy delete --if-match <etag>`) 리소스 그룹을 삭제한 뒤 azd 환경의 `RULES_STORE_ENABLED`를 `false`로 되돌립니다. 정책이 남아 있으면 Blob을 지울 수 없어 리소스 그룹 삭제가 막히기 때문입니다. **locked 정책은 지울 수 없으므로** 보존 기간이 끝날 때까지 규칙 계정·리소스 그룹 삭제가 실패합니다. App Configuration은 소프트 삭제를 켜지 않았습니다.

## 규정 해설 최초 전환

심사역 채팅의 [규정 해설 검색](../architecture.md#규정-해설-검색2026-12-22)([ADR-015](../adr/ADR-015-policy-manual-search.md))을 라이브에 켜는 순서입니다. 규칙 저장소 전환(`RULES_STORE_ENABLED`)과는 독립입니다. 콘솔은 해설 manifest를 규칙 계정 `rulesets` 컨테이너에서 `MANUAL_MANIFEST_CONTAINER_URL`로 읽는데, 이 계정과 콘솔 읽기 권한은 스위치와 관계없이 늘 있습니다(2026-12-25).

1. `python -m ops window open --acr` → `python -m ops deploy console`, `python -m ops deploy eval`(`job-rules`가 쓰는 이미지에 해설 원문이 들어 있어야 합니다). 설정이 없으면 새 콘솔도 해설 없이 동작합니다.
2. `python -m ops deploy --provision`(또는 `azd provision`)으로 임베딩 배포 `text-embedding-3-small`, 검색 역할(`id-console` 읽기, `id-rules` 색인), `ca-console`·`job-rules`의 `MANUAL_SEARCH_ENDPOINT` 등 환경 변수를 만듭니다.
3. 해설을 게시·색인합니다.
   ```powershell
   python -m ops rules manual usd-v1
   python -m ops rules manual usd-v2
   python -m ops rules status   # drift [], 문서 수 = 코드 수 × 3
   ```
   `rules manual`은 본문 다음에 단락별 해시 manifest(`manual-<version>-r<N>.manifest.json`)도 올립니다. `rules index`는 manifest를 올리지 않습니다. 콘솔은 manifest가 없는 버전의 해설을 보이지 않으므로(fail-closed), manifest가 생기기 전(2026-12-25 이전)에 색인한 환경은 버전마다 `rules manual <version>`을 다시 실행합니다. `rules status`가 `issue: manifest`를 보고하면 같은 조치입니다.
4. 콘솔에서 R108에 걸린 신청의 심사 도우미에 "What should I verify for R108?"를 물어 `manual.R108.verify` 인용을 확인하고, App Insights에서 `customEvents | where name == "manual_retrieval"`을 봅니다. 끝나면 `python -m ops window close`.

## Service Bus 구독 규칙 확인

`ops resume`이나 프로비저닝(`window close`·`window open` 등) 뒤에 Service Bus 모드 사후 재생을 쓸 거라면 두 구독에 `subject-label` 규칙만 남아 있는지 확인합니다. 2026-11-03 리허설에서 Bicep이 `$Default` 이름으로 PUT한 CorrelationFilter가 남지 않고 자동 `1=1` 규칙도 사라져 구독 규칙이 0개가 되었고, 그 결과 재생 메시지가 모두 버려졌습니다. 이를 고치려고 `subject-label`(label = 토픽 이름) CorrelationFilter 규칙을 추가했습니다(커밋 `8cfe7d1`). 이름은 `azd env get-values`의 `AZURE_RESOURCE_GROUP`과 Service Bus 네임스페이스에서 읽습니다.

```powershell
az servicebus topic subscription rule list -g <resource-group> --namespace-name <servicebus-namespace> `
  --topic-name flow.updated --subscription-name early-warning --query "[].name" -o tsv
az servicebus topic subscription rule list -g <resource-group> --namespace-name <servicebus-namespace> `
  --topic-name repayment.updated --subscription-name collections --query "[].name" -o tsv
```

기대값은 두 명령 모두 `subject-label` 한 줄입니다. 규칙이 비어 있으면 재생이 시작돼도 메시지가 전달되지 않으니 `ops deploy`나 프로비저닝을 다시 확인합니다.
