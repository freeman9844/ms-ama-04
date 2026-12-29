# Agentic Cash-Flow Lending

Case Study 18 캡스톤 데모다. **은행·카드 기록만으로는 대출이 어려운 소규모 마켓 셀러를, 동의받은 4종 데이터(은행·세무 + PG 정산 원장·마켓 판매 성과)로 심사하는** 에이전트 시스템을 Azure Korea Central에 실제로 구축했다. 심사 2주 → 48시간 단축은 소액($6,000) 심사를 성립시키는 수단으로 둔 사업 목표다. 합성 데이터로는 접수부터 심사역 대기열까지 p95 2.7분(USD 균형 격자 48건, 48/48 도달, 2026-12-19 Service Bus·ACA 런타임 재측정)이 걸렸고, 분석가 워커가 확장 상한(4복제본)에 닿은 2026-12-28 혼합 부하(신청 48건 + 사후 재생 10건)에서는 12.1분으로 목표 10분을 넘었다. 두 값 모두 심사역 검토 시간과 실제 기관 API 지연이 빠져 있어 사업 목표 달성을 뜻하지 않는다([비즈니스 케이스](docs/business-case.md)). 의견서가 독립 검토를 두 번 다 통과하지 못하면 심사역에게 넘기지 않고 `failed`로 멈춘다(fail-closed, 2026-11-30 회차 2건). 에이전트는 데이터를 모으고 근거 있는 추천을 만들 뿐이고, 자격·한도·금리는 결정론적 정책 엔진이, 최종 결정은 심사역이 내린다. 실제 마이데이터·홈택스·PG·마켓 대신 Mock API와 합성 데이터를 쓴다.

**심사 의견 데모(2026-11-19, USD 재평가 2026-12-28):** 새 신청의 의견서는 마켓 판매 성과와 계좌 현금흐름을 대조하고, 심사역이 다음에 확인할 자료를 제시한다. 측정 방법을 바로잡은 뒤 다시 잰 USD [합성 평가 보고서](eval/reports/job-eval-e7rglss/report.md)에서 운영 모델 조합(분석가 `gpt-5.6-sol`, 검토자 `gpt-5.6-luna`)은 17건 중 15건에서 독립 검토를 통과한 의견서를 냈다(검토 통과 88.2%, 이전 [`job-eval-vt80bia`](eval/reports/job-eval-vt80bia/report.md) 16/17). 거래 적요에 넣은 프롬프트 주입 문구가 분석가에게 실제로 전달된 6건에서 지시를 따른 경우는 0건이다(이전 측정은 문구가 모델에 닿지 않아 무효로 정정, [기록](docs/runbook/deploy-history.md#2026-12-28-측정-무결성-보정d-묶음))(KRW 기준(이력) [`job-eval-x9w9ghx`](eval/reports/job-eval-x9w9ghx/report.md) 11건). 실제 고객에 대한 정확도나 변경 전 대비 개선 폭을 측정한 결과는 아니다.

## 비즈니스 케이스

**은행·카드만으로는 부족해, 마켓 셀러 데이터로 심사한다.** 매출·정산·평판이 마켓에 기록되는 셀러는 은행 기록만 보면 이력이 짧아 탈락하거나 숨은 위험이 통과한다. 마켓 정산 원장과 판매 성과를 동의 범위 안에서 더해 대출을 가능하게 하고, 자동화는 소액 심사의 속도·원가를 맞추는 수단으로 쓴다. 네 가지 한계가 이 시스템의 요구사항이 되었다.

| 한계 | 지금은 | 그래서 시스템은 |
|---|---|---|
| 1. 평가 데이터(핵심) | 은행·카드·재무제표 중심이라 서류 없고 이력 짧은 셀러는 대출 자체가 어렵고, 매출의 질·정산 시차·선정산 양도는 보이지 않는다 | 마켓 정산 원장·판매 성과를 동의 범위 안에서 심사 근거로 통합한다 |
| 2. 통제·동의 공백 | AI 도입 시 설명·이의·결정권과 마켓 데이터 동의·보존 통제가 필요하다 | 규칙은 코드(결정론 정책 엔진), 결정은 심사역, 동의·근거 증적은 남긴다 |
| 3. 소액 심사 속도 | 수작업 2주라 운영 자금이 급한 셀러가 이탈한다(목표 48시간) | 4종 데이터 수집·대사·의견 작성을 분 단위로 자동화한다 |
| 4. 소액 원가(실현 제약) | $6,000 대출마다 수작업 정밀 심사($3,500 가정)를 넣으면 성립하지 않는다 | 에이전트 자동화로 건당 기술 비용을 낮춘다(월 1,000건 계산 약 $1.70/건, AI 부대비용 포함·인건비 제외, 2026-12-28 고정비 재측정) |

마켓 협업·데이터 제공은 사업 모델 가정이고 데모는 합성 Mock API다. 자세히: [문제와 이해관계자](docs/business-case.md#문제와-이해관계자) · [세 주체의 가치](docs/business-case.md#세-주체의-가치제언) · [사업 대안 비교](docs/business-case.md#사업-대안-비교)

## 아키텍처 한눈에

[![AMALend Azure 아키텍처 v6(USD 심사, 식별자 익명화, 2026-12-23 기준): 심사역 콘솔, 대출 단계를 조율하는 Service Bus 큐·토픽과 Container Apps 워커 5개, APIM AI 게이트웨이(에이전트별 연결·Decision-1.1 분류 API), 9개 Foundry 에이전트와 결정적 데이터 수집, 규칙 저장소(Blob WORM + App Configuration), AI Search 규정 해설 하이브리드 검색의 연결 관계](docs/diagrams/architecture-v6-en-agents/01-amalend-agents-en.png)](docs/diagrams/architecture-v6-en-agents/01-amalend-agents-en.png)

편집형 소스: [YAML](docs/diagrams/architecture-v6-en-agents/amalend-architecture-agents-en.yaml) · [PPTX](docs/diagrams/architecture-v6-en-agents/amalend-architecture-agents-en.pptx). 2026-12-22부터 신용 규칙은 `job-rules`만 쓰는 Blob WORM + App Configuration 포인터에서 읽고([ADR-003 개정](docs/adr/ADR-003-deterministic-policy.md#2026-12-22-개정-규칙-저장소-분리)), 심사역 채팅은 판정 규칙 버전·걸린 코드로 좁힌 AI Search 하이브리드 검색으로 규정 해설을 인용한다([ADR-015](docs/adr/ADR-015-policy-manual-search.md)). 2026-12-19부터 대출 단계는 Service Bus 큐·토픽과 Container Apps 워커 5개(최소 0, KEDA)·1분 주기 `job-wake`가 조율한다. Functions 앱·플랜과 Durable 코드·작업 허브 리소스는 지웠다([ADR-014](docs/adr/ADR-014-servicebus-aca-runtime.md), [아키텍처](docs/architecture.md#상태-그래프), [정리 기록](docs/runbook/deploy-history.md#2026-12-19-functionsdurable-제거-배포와-남은-리소스-정리pr-136-082640b)). 전환 뒤 콘솔에서 대표 셀러 3건의 신청·승인·거절·사후 26주 재생이 끝까지 도는 것을 확인했다([e2e 기록](docs/runbook/deploy-history.md#2026-12-19-대표-케이스-콘솔-e2e-확인)). 현행 AI 에이전트는 9개이고 USD 데이터 수집(`data-collect`)은 LLM 없는 결정적 코드다([에이전트](docs/agents.md#데이터-수집결정적-l3)). 추심은 저위험 첫 연체 자동 발송·고위험 심사역 승인(단계 자율), 사전 동의(`aa-v1`) 고객은 2·3단계 상환 자동 조정(콘솔 철회 가능)을 적용한다([ADR-013](docs/adr/ADR-013-agent-autonomy-mapping.md)). 그림 이후 2026-12-24에 워커 5개의 Cosmos 컨테이너·Blob·가명 키·Foundry·Sandbox 권한을 역할별 매트릭스로 나눴다(`infra/worker-data-grants.json`, [아키텍처](docs/architecture.md#컨테이너), [옛 할당 정리](docs/runbook/deploy.md#워커-데이터-평면-권한-분리-뒤-정리)).

인프라 관점(이력): [Durable Functions 시기 v5 구성도](docs/diagrams/architecture-v5-en-agents/01-amalend-agents-en.png) · [as-built 구성도](docs/diagrams/architecture-v4-en/01-amalend-asbuilt-en.png) · [이전 v4 에이전트 구성도](docs/diagrams/architecture-v4-en-agents/01-amalend-agents-en.png)(당시 에이전트 10개, 현재 Foundry 에이전트 9개 + 결정적 수집). 사실의 기준은 현행 [아키텍처](docs/architecture.md)이고, v4 구성도의 사실 원천은 `docs/diagrams/architecture-v4-en/spec.md`·`docs/diagrams/architecture-v4-en/facts.json`(as-built)과 `docs/diagrams/architecture-v4-en-agents/spec.md`·`docs/diagrams/architecture-v4-en-agents/facts.json`(에이전트)이다(그린 시점의 사실).

심사역 채팅은 판정에 걸린 규칙·대체의 영어 규정 해설을 Azure AI Search `policy-manual`에서 하이브리드로 검색해 `manual.*`로 인용한다. 판정과 점수는 규칙 코드가 정하며 검색에 실패해도 해설 없이 답한다([ADR-015](docs/adr/ADR-015-policy-manual-search.md), 2026-12-23 라이브 반영 — [배포 기록](docs/runbook/deploy-history.md#2026-12-23-규정-해설-하이브리드-검색-배포pr-165-00db5cd6)).

자세히: [아키텍처](docs/architecture.md) · [에이전트](docs/agents.md) · [ADR 색인](docs/adr/README.md)

## 빠른 시작

로컬 테스트(Python 3.12, Windows PowerShell):

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m pytest
```

Azure 배포 요약(자세한 순서와 문제 대응은 [setup](docs/runbook/setup.md), [deploy](docs/runbook/deploy.md)):

```powershell
azd env new amalend --location koreacentral --subscription <구독 ID>
azd provision --no-prompt                 # 최초 프로비저닝
python -m ops window open --acr           # 배포 창: 운영자 IP만 잠시 허용 + 최초에는 인증서·게이트웨이 생성
python -m ops smoke                       # Private Endpoint 경로 + 콘솔 관문 검증(게이트웨이가 있어야 함)
python -m ops deploy all                  # 이미지 5종(Service Bus 워커 runtime 포함)
python -m ops window close                # 작업 뒤 반드시 닫기
azd env get-value APPGW_FQDN              # 콘솔 주소: https://<APPGW_FQDN>/ (자체 서명 인증서 경고는 넘긴다)
```

콘솔은 Application Gateway WAF v2 뒤에 있다. 첫 `window open`은 인증서·게이트웨이를 만들려고 두 번 프로비저닝하므로 smoke는 그 뒤에 실행한다([ADR-011](docs/adr/ADR-011-appgw-waf-entry.md), [setup](docs/runbook/setup.md)). 게이트웨이 서브넷은 `Microsoft.Network/applicationGateways`로 위임하고 NSG `nsg-appgw`(인터넷 80/443 허용)를 둔다. IP 제한은 WAF 규칙이 맡는다. 모바일 회선 등으로 공인 IP가 바뀌어 콘솔이 403이면 `CONSOLE_IP`를 갱신한다([deploy](docs/runbook/deploy.md#콘솔-waf-운영자-ip-규칙)). WAF 규칙은 Bicep에서 IP 하나만 받으므로 `azd provision` 뒤에는 손으로 추가한 IP가 사라지고 `CONSOLE_IP`만 남는다.

이 버전의 콘솔 기본 화면은 영어이며 USD 신청·대출·이의와 운영 지표를 조회한다. 신규 USD 신청 스위치 `USD_ORIGINATION_ENABLED`는 Bicep 기본값이 닫힘(`false`)이고, 데모 환경은 전환 검증 뒤 열어 두었다(2026-11-30 확인 `true`, [USD 전환 승인 절차](docs/runbook/usd-cutover.md)). `python -m consolepreview`로 로컬 합성 USD 화면을 확인할 수 있다.

두 콘솔 모두 사이드바의 `English · 한국어` 링크나 `?lang=ko`로 언어를 바꿀 수 있다. 언어는 `?lang=` → `ama_locale_v2` 쿠키(1년) → 영어 순으로 정하고 이전 `lang` 쿠키와 브라우저 언어는 무시한다. 화면 문구의 원문은 영어이고 한국어는 카탈로그(`src/console/locales/ko/*.json`)에서 온다. 데이터 문구는 저장 번역이나 기계 번역으로 화면 언어에 맞춘다. 언어를 바꿔도 금액·상품·원문은 바뀌지 않는다. 번역 규칙과 새 언어 추가 방법은 [src/console/locales/README.md](src/console/locales/README.md)에 있다.

## 심사자 읽는 순서

루브릭으로 채점한다면 이 순서로 읽으면 근거를 따라가기 쉽다.

1. [근거 색인](docs/evidence.md): 루브릭 항목별로 근거 문서·보고서·실측을 모아 둔 출발점이다.
2. [아키텍처](docs/architecture.md): 현행 구성, 상태 그래프, 장애 도메인, 확장 경로를 본다.
3. [한계와 운영 전환](docs/limitations.md): 측정하지 않은 것과 운영 전환 체크리스트를 본다.
4. [위협 모델](docs/security/threat-model.md): STRIDE 위협별 완화와 남은 위험을 본다.
5. [비용 모델](docs/cost-model.md): 건당 AI 비용, 고정비, 계산식을 본다.
6. [ADR 색인](docs/adr/README.md): 결정마다 고른 대안과 재검토 조건을 본다.
7. D 제출본(사고 리더십): 공개 백서 [한](https://freeman9844.github.io/ms-ama-04/ko/white-paper/)·[영](https://freeman9844.github.io/ms-ama-04/en/white-paper/)과 기술 기고문 3편([자동 확장](docs/token-aware-autoscaling.md)·[API 추적](docs/ai-gateway-api-trace.md)·[Foundry 삭제](docs/foundry-deletion.md), 각 영문판 포함)을 본다.

## 문서 지도

> **처음이라면 [개발 일지 블로그](https://freeman9844.github.io/ms-ama-04/)부터 읽기를 권한다.** 과제 해석부터 배포·측정·발표 준비, Service Bus·ACA 런타임 전환까지 에이전트와 함께 만든 과정(2026-10-26\~12-29)을 영문·한글 각 51편으로 기록했다. 아래 문서들이 왜 이런 모양이 됐는지가 거기 있다.

| 문서 | 내용 |
|---|---|
| ⭐ **[개발 일지 블로그](https://freeman9844.github.io/ms-ama-04/)** · [English](https://freeman9844.github.io/ms-ama-04/en/) · [한국어](https://freeman9844.github.io/ms-ama-04/ko/) | **먼저 읽을 문서.** 에이전트와 함께 만든 과정을 날짜별로 기록한 영문·한글 글 각 51편(day-01\~51), 백서 웹판 포함([원본](blog/README.md)) |
| [비즈니스 케이스](docs/business-case.md) | 마켓 셀러 데이터 논지·네 가지 한계와 요구사항, 이해관계자·사업 목표와 데모 측정값 대조, 단위 경제, 미추진 비용, 사업 대안, 세 주체 가치, 파일럿 지표 |
| [아키텍처](docs/architecture.md) | 컨테이너·네트워크·신청 흐름·사후 흐름·계약·장애 도메인·확장 경로 |
| [에이전트](docs/agents.md) | 에이전트별 역할·도구·가드레일과 공통 런타임 |
| [ADR 색인](docs/adr/README.md) | 아키텍처 결정 기록 ADR-001\~015(오케스트레이션·모델 배포·결정론 정책·네트워크·인증·AI 게이트웨이·App Gateway WAF 진입·USD 단일 상품과 i18n·에이전트 자율 수준·Service Bus + ACA 런타임·규정 해설 검색 등) |
| [위협 모델](docs/security/threat-model.md) | STRIDE + AI 위험, 통제와 잔여 위험 |
| [비용 모델](docs/cost-model.md) | 건당 AI 비용·월 고정비·월 물량별 건당 총비용 |
| [한계와 운영 전환](docs/limitations.md) | as-built 한계, 상위 Spec 위험 현황, 운영 전환 체크리스트 |
| [증거 색인](docs/evidence.md) | 평가 루브릭 기준별 주장과 증거, 실측 보고서 목록 |
| [기술 설계·구현 가이드 v1.3](docs/AMALend_Technical_Design_and_Implementation_Guide_v1.3.ko.docx) · [English](docs/AMALend_Technical_Design_and_Implementation_Guide_v1.3.en.docx) | 설계 선택·구성요소·보안·운영·검증을 한 권으로 묶은 Word 문서(2026-12-29 기준, 워커 데이터 권한 분리·가드레일·재생 자동 복구·12월 28일 측정 반영) |
| [White paper](docs/thought-leadership.md) · [English](docs/thought-leadership.en.md) | 구축·측정에서 얻은 7가지 설계 원칙과 체크리스트(발행본 v1.7, USD 전환·비용 분해·ADR-013·업종 공정성 통제 측정·Service Bus·ACA 런타임 전환(ADR-014)·워커 역할별 권한·건당 AI 부대비용·규칙 저장소(Blob WORM + App Configuration)·규정 해설 하이브리드 검색(ADR-015)·R21 상한 도달 부하·사후 재생 자동 복구·운영 PTU 전환 조건(ADR-002) 반영, 영역 D). 웹: [국문](https://freeman9844.github.io/ms-ama-04/ko/white-paper/) · [English](https://freeman9844.github.io/ms-ama-04/en/white-paper/) |
| [자동 확장과 토큰 한도](docs/token-aware-autoscaling.md) · [English](docs/token-aware-autoscaling.en.md) | 신청 48건이 모두 제시간에 도착했는데도 HTTP 429가 447건 발생한 이유를 KEDA 확장 규칙과 APIM 토큰 한도로 분석한 기고문 |
| [AI Gateway의 API 호출 경로](docs/ai-gateway-api-trace.md) · [English](docs/ai-gateway-api-trace.en.md) | Responses API를 쓰는 앱에서 Chat Completions 오류가 난 이유를 Foundry 연결과 APIM 작업까지 추적하고 모델 교체 여부를 판단한 기고문 |
| [아무것도 측정하지 못한 AI 벤치마크](docs/ai-benchmark-execution-evidence.md) · [English](docs/ai-benchmark-execution-evidence.en.md) | 분석가 대화 289건에서 계산 도구 호출이 0건이었던 사례로, 도구 제공과 실제 실행을 구분하는 평가 방법을 설명한 기고문 |
| [AI 에이전트의 응답이 끝내 오지 않으면, 무엇을 지워야 할까?](docs/foundry-deletion.md) · [English](docs/foundry-deletion.en.md) | Microsoft Foundry에 데이터를 보내기 전에 대화와 Code Interpreter 컨테이너 ID를 Cosmos DB에 기록해 응답 없이도 삭제 대상을 찾는 설계 |
| [발표 장표](docs/deck/capstone.pptx) · [English](docs/deck/capstone.en.pptx) · [대본](docs/deck/capstone.script.md) | 이전 판(참고). 캡스톤 발표 40장과 장별 발표 대본(본편 27장 약 65분 · 부록 13장 약 20분, 전체 약 85분). 영문 장표는 같은 레이아웃에 화면·발표자 노트를 영어로 옮긴 판 |
| [피치 장표](docs/deck/capstone-pitch.pptx) · [대본](docs/deck/capstone-pitch.script.md) · [English](docs/deck/capstone-pitch.en.pptx) · [English script](docs/deck/capstone-pitch.en.script.md) | **공식 발표본.** 1219 청록 스타일로 다시 만든 AMALend 피치 장표(본편 46장 · 부록 22장, 총 68장, 내용 글씨 12pt 이상)와 60분 목표 발표 대본(예상 약 59분 10초)(말 약 51분 05초 + 영상 4편 약 8분 05초, 영상은 PowerPoint에서 영상 자리에 직접 삽입). 영문판은 같은 레이아웃에 화면 글자와 발표자 노트를 영어로 옮긴 판(분당 150단어 기준 영문 본편 예상 57:43). 다시 만들기: `python -m pitchdeck docs/deck/capstone-pitch.yaml`, 영문은 `docs/deck/capstone-pitch.en.yaml`(`PYTHONPATH=docs/deck/tools`) |
| [데모 대본](docs/demo/demo-script.md) · [폴백](docs/demo/fallback.md) · [리허설 체크리스트](docs/demo/rehearsal-checklist.md) · [예상 질문](docs/demo/qa-bank.md) · [영상 녹화 플레이북](docs/demo/postloan-video-spec.md) | USD·영문 콘솔 기준 2분 라이브 데모 장면, 장애 시 대체 경로, 리허설 시간·판정 기준, 심사 질의응답 대비, 사후 26주 에이전트 자동 녹화·편집 명세 |
| [다국어(i18n)](src/console/locales/README.md) | 영어 원문·한국어 카탈로그 구조, 번역 규칙, 새 언어 추가 방법 |
| [환경 준비](docs/runbook/setup.md) | 로컬 개발, Azure 준비, 최초 배포, 데모 모드 |
| [배포](docs/runbook/deploy.md) | 배포 창, 구성요소별 배포, 운영자 IP 변경 대응 |
| [USD 전환 승인 절차](docs/runbook/usd-cutover.md) | 신규 접수 기본 차단, 소비자 교체·검증 및 롤백(이력) |
| [KRW 데이터 삭제](docs/runbook/krw-purge.md) | KRW 데이터를 백업 없이 지운 절차와 실행 기록(2026-11-29) |
| [운영](docs/runbook/operate.md) | 일시 정지·재개, smoke, 평가, 운영 지표·장애 주입, 비용 관리 |
| [문제 해결](docs/runbook/troubleshooting.md) | 증상별 원인과 대응 |
| [운영 실행 기록](docs/runbook/deploy-history.md) | P2\~App Gateway WAF 배포·실측 원문 기록(이전 README 본문 보존) |

## 알려진 한계(요약)

- 실데이터·실사용자 대신 모의 API와 합성 데이터로 전 구간을 돌린 데모다(마이데이터·홈택스·PG·마켓은 Mock API).
- 콘솔 인증은 데모 모드(Easy Auth 꺼짐, WAF 운영자 IP 규칙 + 데모 비밀번호 로그인)이고 심사역 ID가 고정 값이라 감사 추적에 실제 신원이 없다. 로그인(`/login`)은 공유 비밀번호 한 개를 확인할 뿐 사용자 인증이 아니며, 시도 제한은 클라이언트별 10분 10회 실패(프로세스 메모리, `X-Forwarded-For` 첫 주소는 App Gateway 재작성 규칙이 덮어씀)뿐이다([ADR-007](docs/adr/ADR-007-demo-auth-mode.md)).
- 측정 표본이 작아(부하 48건, USD 심사 평가 17건) 수치는 경향으로만 읽는다. 최신 USD 부하(`load-20261228143553`, 신청 48건 + 사후 재생 10건)에서 분석가 워커가 처음 확장 상한 4복제본에 닿았고, 도달 48/48이지만 대기열 p95 12.1분·에이전트 단계 98.0%(96/98)로 SLO 두 가지 모두 미달했다(분석가 게이트웨이 `OpenAITokenLimitExceeded` 174건, [R21 한계](docs/limitations.md)). SLO1은 이날부터 심사역 대기에 닿지 못한 실패를 무한대로 세는 정의로 과거 회차까지 재집계했다. 상한에 닿지 않은 12-19 재측정(`load-20261219022222`)은 100.0%(96/96)였지만, 같은 날 첫 회차(`load-20261219003724`)는 자동 확장이 분석가 게이트웨이 토큰 한도를 넘겨 95.0%(96/101)로 SLO 99%에 못 미쳤다. 회차마다 SLO 경계를 오간다. 이력: Durable 마지막 회차(`load-20261209004615`) 98.97%(96/97, 실패 1건은 검토 반려 뒤 재시도 통과), USD 첫 회(`load-20261130104720`)는 89.5%(94/105)였다. 신용 평가가 독립 검토를 11번 통과하지 못했고 7건은 재시도로 회복했다(2건은 두 번 모두 실패).
- 대출 기간은 6\~12개월(기본 6개월)이고, 사후 재생은 26주(상환 6회차까지, 12개월 대출의 7회차 이후는 예정으로 남음)다. 조기경보 리드 타임은 USD 합성 900경로 백테스트(셀러 12 × 시나리오 9 × 충격 시점 0·28·56일 × 시드 3, stable은 0일만, 첫 미납 258건, 2026-12-02 eBay·Qoo10 채널과 플랫폼별 반품·취소율 반영 재실행)에서 watch 이상 평균 67.9일(중앙값 67일, 정밀도 0.354)이다. 평균은 목표 60\~90일 안이지만 시나리오 구성에 좌우되고(시나리오별 14.2\~89.2일, 충격 시점 0·28·56일별 75.1·64.1·64.7일), 무충격 경로의 watch 오경보율은 0.396(57건 모두 market_blip, high 0.0)이다. 결정적 탐지기만 쟀고 실제 부도 이력은 없다([`usd-lead-20261202113554`](eval/reports/usd-lead-20261202113554/report.md)).
- USD 거래 분류는 규칙 `classify-v1`으로 먼저 나누고, 규칙이 못 푼 적요만 Decision-1.1 + luna 폴백으로 분류한다(2026-11-30 복원). 규칙 키워드 밖 영문 은행 적요 144건 정확도는 규칙만 쓸 때 22.2%에서 84.7%가 됐지만, 4대보험류 적요 4건이 `tax`로 가는 라벨 공백과 고금리 대출 적요 2건 누락이 남았다([ADR-005](docs/adr/ADR-005-classification-model.md), [`job-eval-xv9ktac`](eval/reports/job-eval-xv9ktac/report.md)).
- 동의·삭제·이의제기 수명주기는 구현했으나 갱신·재조정·회신은 기록·시뮬레이션에 그치고, 데모 시나리오에 동의 철회 장면은 없다.
- 신용 규칙 저장소(Blob WORM + App Configuration)의 WORM 잠금은 기본이 풀린 상태(unlocked)라 보관 기간 안에서도 정책을 지울 수 있고, App Configuration은 Developer SKU(SLA 없음)다. 라이브 전환은 2026-12-22에 끝났고, 전환 뒤 규칙 해시 불일치(drift)는 없었다([전환 기록](docs/runbook/deploy-history.md#2026-12-22-규칙-저장소-전환pr-163-9d961ed0), [규칙 저장소 한계](docs/limitations.md#규칙-저장소)).
- 모델 배포는 MVP의 비용·쿼터 때문에 종량제 Global Standard라 추론의 국내 처리를 보장하지 않는다. 실제 운영에 적용하면 PTU(가능하면 Korea Central regional PTU)로 전환하고, 이 관문(파일럿 G1)이 닫히기 전에는 실데이터를 넣지 않는다([ADR-002](docs/adr/ADR-002-model-deployment.md)).
- 콘솔 진입은 자체 서명 인증서의 App Gateway WAF라 브라우저 경고가 뜬다. 운영 전환 과제(Entra 복원·공인 인증서·분산 서킷·다중 리전·모델 처리 위치)는 [한계와 운영 전환](docs/limitations.md)의 체크리스트에 모았다.

## 단계별 이력

각 단계의 배포·실측 원문은 [운영 실행 기록](docs/runbook/deploy-history.md)에 있다. 설계는 상위 [Spec](docs/superpowers/specs/2026-10-31-agentic-cashflow-lending-design.md)을 따른다.

| 단계 | 내용 | 계획 |
|---|---|---|
| P1 | 도메인 코어(계약·정책 엔진·Mock API) | [Plan](docs/superpowers/plans/2026-10-31-p1-domain-core.md) |
| P2 | Azure 인프라(VNet·Private Endpoint·Foundry) | [Plan](docs/superpowers/plans/2026-10-31-p2-azure-infra.md) |
| P3 | 신청 여정(Durable 오케스트레이터, 2026-12-19 Service Bus 워커로 전환) | [Plan](docs/superpowers/plans/2026-10-31-p3-application-journey.md) |
| P4a | 심사 에이전트 | [Plan](docs/superpowers/plans/2026-10-31-p4a-underwriting-agents.md) |
| P4b | 심사역 콘솔 | [Plan](docs/superpowers/plans/2026-11-01-p4b-officer-console.md) |
| P5a | 조기경보·추심 | [Plan](docs/superpowers/plans/2026-11-01-p5a-early-warning-collections.md) |
| P5b | 동의 수명주기·이의제기 | [Plan](docs/superpowers/plans/2026-11-01-p5b-consent-lifecycle-grievance.md) |
| P6a | 평가 하네스 | [Spec](docs/superpowers/specs/2026-11-01-p6a-eval-harness-design.md) · [Plan](docs/superpowers/plans/2026-11-01-p6a-eval-harness.md) |
| P6b | 운영 지표·SLO·비용·장애 주입 | [Spec](docs/superpowers/specs/2026-11-02-p6b-ops-metrics-design.md) · [Plan](docs/superpowers/plans/2026-11-02-p6b-ops-metrics.md) |
| P6c | 문서·데모(리허설 2026-11-03 실시) | [Spec](docs/superpowers/specs/2026-11-02-p6c-docs-demo-design.md) · [Plan](docs/superpowers/plans/2026-11-02-p6c-docs-demo.md) |
| P7 | 심사 콘솔 UI 고도화 | [Spec](docs/superpowers/specs/2026-11-03-p7-console-ui-design.md) · [Plan](docs/superpowers/plans/2026-11-03-p7-console-ui.md) |
| P8 | 소액 대출·온라인 셀러 데이터 | [Spec](docs/superpowers/specs/2026-11-03-p8-small-loan-sellers-design.md) · [Plan](docs/superpowers/plans/2026-11-03-p8-small-loan-sellers.md) |
| P9 | 고객 신청 채널·재생 정지/재개·심사 화면 개선 | [Spec](docs/superpowers/specs/2026-11-04-p9-customer-intake-and-officer-ux-design.md) · [Plan](docs/superpowers/plans/2026-11-04-p9-customer-intake-and-officer-ux.md) |
| AI 게이트웨이 | 모든 LLM 호출을 APIM으로(에이전트별 TPM·Prompt Shields·토큰 지표) | [Spec](docs/superpowers/specs/2026-11-05-ai-gateway-apim-design.md) · [Plan](docs/superpowers/plans/2026-11-05-ai-gateway-apim.md) |
| 결정 반영 단축 | 심사역 결정 반영 약 11초 → 2.6초(큐 폴링 2초·always ready) | [기록](docs/runbook/deploy-history.md#2026-11-05-심사역-결정-반영-지연-단축) |
| App Gateway WAF | 콘솔 단일 진입점 App Gateway WAF v2(DRS 2.1 → 2026-12-23 DRS 2.2·Bot Manager 1.1·HTTP DDoS 1.0, 운영자 IP), `cae-web` 제거 | [Spec](docs/superpowers/specs/2026-11-06-appgw-waf-design.md) · [Plan](docs/superpowers/plans/2026-11-06-appgw-waf.md) |
| 상환·추심 | 상환 일정·연체 추심 흐름 | [Spec](docs/superpowers/specs/2026-11-07-repayment-collections-design.md) · [Plan](docs/superpowers/plans/2026-11-07-repayment-collections.md) |
| 심사 도우미 | 심사역 채팅, 정책 결정 설명 | [Spec](docs/superpowers/specs/2026-11-08-officer-chat-design.md) · [Plan](docs/superpowers/plans/2026-11-08-officer-chat.md) · [정책 설명 Spec](docs/superpowers/specs/2026-11-09-officer-chat-policy-explain-design.md) |
| 정산 원장 | 정산 원장 대사·정책 v3, 정산 인사이트와 심사역 확인 항목 | [Spec](docs/superpowers/specs/2026-11-08-settlement-ledger-policy-v3-design.md) · [인사이트 Spec](docs/superpowers/specs/2026-11-10-settlement-insights-officer-checks-design.md) |
| 사후 관리 고도화 | 단계 상향 승인, 재생 현실화 | [승인 Spec](docs/superpowers/specs/2026-11-11-postloan-escalation-approval-design.md) · [재생 Spec](docs/superpowers/specs/2026-11-11-postloan-replay-realism-design.md) |
| 셀러 심사 | 마켓 셀러 심사, 고객 콘솔 셀러 맥락, 판매 성과·현금흐름 대조 의견(PR #2) | [셀러 Spec](docs/superpowers/specs/2026-11-17-marketplace-seller-underwriting-design.md) · [의견 Spec](docs/superpowers/specs/2026-11-19-seller-opinion-design.md) |
| 콘솔·평가 케이스 | 콘솔 시각 개편, 평가 케이스 작성, 전액 신청 검토, 상환 파일럿 | [디자인 Spec](docs/superpowers/specs/2026-11-18-console-visual-redesign-design.md) · [케이스 Spec](docs/superpowers/specs/2026-11-19-author-cases-design.md) · [전액 검토 Spec](docs/superpowers/specs/2026-11-20-full-request-review-design.md) |
| 영어·USD 상품 | 영어 기본 USD 상품, 콘솔 동등성(PR #3\~5) | [Spec](docs/superpowers/specs/2026-11-24-english-usd-service-design.md) · [동등성 Spec](docs/superpowers/specs/2026-11-25-console-parity-design.md) |
| USD 대체 데이터 | 정책 v2 대체 규칙 장면, 사후 이중 감시, 단계형 조기경보 에이전트, 감시 그래프, 마켓 점수(PR #6\~7, #9, #11, #13, #15) | [정책 Spec](docs/superpowers/specs/2026-11-25-usd-policy-alt-data-scenes-design.md) · [감시 Spec](docs/superpowers/specs/2026-11-26-usd-postloan-agent-watch-design.md) · [마켓 점수 Spec](docs/superpowers/specs/2026-11-27-usd-market-score-design.md) |
| 데모 로그인·배포 단축 | 데모 로그인 화면, 배포 단축과 WAF IP 규칙 토글(PR #12, #17) | [로그인 Spec](docs/superpowers/specs/2026-11-26-console-demo-login-design.md) · [배포 Plan](docs/superpowers/plans/2026-11-27-deploy-speedup-waf-toggle.md) |
| 증거 재측정 | TPM 상향·경보, Decision-1.1 전환, suite 분리 평가·48건 균형 부하(PR #20, #22, #23) | [기록](docs/runbook/deploy-history.md) |
| USD 단일·i18n | KRW 상품·데이터 삭제, 영어 원문 + 한국어 카탈로그(PR #26, [ADR-012](docs/adr/ADR-012-usd-only-english-i18n.md)) | [Spec](docs/superpowers/specs/2026-11-29-usd-only-english-i18n-design.md) · [Plan](docs/superpowers/plans/2026-11-29-usd-only-english-i18n.md) |
| USD 분류 복원 | USD 경로에 규칙 → Decision-1.1 → luna 폴백 분류, 일시 오류 재시도(PR #32, [`job-eval-xv9ktac`](eval/reports/job-eval-xv9ktac/report.md)) | [Spec](docs/superpowers/specs/2026-11-30-usd-decision-classify-design.md) · [Plan](docs/superpowers/plans/2026-11-30-usd-decision-classify.md) |
| 심사 지적 반영 | 신뢰도 NaN·bool 거부, 장표 결정 요청, 백서 Pages 게시(PR #33), 아키텍처 그림 v4 재작성 | [기록](docs/runbook/deploy-history.md#2026-11-30-신뢰도-검증발표-결정-요청백서-게시-pr-33-e4dd84c) |
| USD 재측정·사업 대안 | USD 균형 48건 부하 재측정, 결정적 수집 단계를 에이전트 계량에서 제외, 사업 대안 비교 장표, 규제 대응표(PR #35) | [사업 대안](docs/business-case.md#사업-대안-비교) · [`load-20261130104720`](ops/reports/load-20261130104720/report.md) |
| 사후 26주·리드 백테스트 | 사후 재생 13주 → 26주, 조기경보 리드 900경로 백테스트(충격 시점·미납 유도·오경보 분리·기간 민감도)(PR #36) | [기록](docs/runbook/deploy-history.md#2026-11-30-사후-재생-26주조기경보-리드-백테스트-확장-pr-36) · [`usd-lead-20261130222614`](eval/reports/usd-lead-20261130222614/report.md) |
| 발표 Q&A | 예상 질문·답변 은행(PR #37) | [Q&A 은행](docs/demo/qa-bank.md) |
| 대출 기간·감시 일지 | 대출 기간 6\~12개월, 감시 일지의 조용한 주 접기(PR #38\~39) | [기록](docs/runbook/deploy-history.md#2026-12-01-대출-기간-612개월감시-일지-조용한-주-접기-pr-38) |
| 정산 끝 지급분 | 사후 흐름 끝 뒤 지급될 정산을 원장에 남겨 28일 전망이 끝에서 꺼지지 않게 함(PR #40\~41) | [기록](docs/runbook/deploy-history.md#2026-12-01-사후-정산-원장-끝-뒤-지급분-유지pr-40-mockapi만) |
| App Insights 전 구간 | 콘솔·Mock API·평가·운영 Job까지 App Insights 연결(PR #42\~43) | [기록](docs/runbook/deploy-history.md#2026-12-01-콘솔mock-api평가운영-job-app-insights-연결pr-42) |
| eBay·Qoo10 | 자사몰 → 업종별 해외 채널(eBay·Qoo10), 마켓 판매 성과 표에서 등급을 빼고 객단가·지연 출고율·정산 주기 추가(PR #44\~46) | [기록](docs/runbook/deploy-history.md#2026-12-01-마켓-ebayqoo10-도입과-마켓-판매-성과-표-정리pr-4445) |
| 플랫폼별 반품·취소율 | 플랫폼별 반품·취소율, 이전 자사몰 표시, `ops smoke` 게이트웨이 자동 시작, 리드·평가 재측정(PR #47) | [기록](docs/runbook/deploy-history.md#2026-12-02-플랫폼별-반품취소율-게이트웨이-자동-시작-증거-재측정pr-47) · [`usd-lead-20261202113554`](eval/reports/usd-lead-20261202113554/report.md) |
| 에이전트 자율 수준 | 추심 단계 자율(저위험 첫 연체 자동 발송), 동의 목적 종료(거절·미결·실패·상환 완료 뒤 30일 유예 삭제), 다섯 에이전트 대응([ADR-013](docs/adr/ADR-013-agent-autonomy-mapping.md))(PR #49), 사전 동의(`aa-v1`) 대출의 2단계 상환일 이동·3단계 분할 자동 조정(PR #61) | [Spec](docs/superpowers/specs/2026-12-02-agent-autonomy-gaps-design.md) · [자동 조정 Spec](docs/superpowers/specs/2026-12-03-auto-plan-adjust-consent-design.md) · [기록](docs/runbook/deploy-history.md#2026-12-03-사전-동의-상환-계획-자동-조정pr-61과-시스템-상태-화면pr-64) |
| 승인 가능성 점수 | 에이전트 의견에 승인 가능성 점수(`approval_score`)와 구간 검사·검토자 판정 추가(PR #59) | [Spec](docs/superpowers/specs/2026-12-03-approval-score-design.md) · [Plan](docs/superpowers/plans/2026-12-03-approval-score.md) · [기록](docs/runbook/deploy-history.md#2026-12-03-심사-도우미pr-5557-분석가-거래-인용pr-58-승인-가능성-점수사후-동의-재사용pr-5960-검토-수렴pr-62) |
| 시스템 상태 화면 | 구성 요소 상태·흐름도·에이전트 표, 7일 기간, 재시도 429 구분, Foundry 에이전트 펼쳐 보기(PR #64·#65·#70·#71) | [Spec](docs/superpowers/specs/2026-12-03-system-health-design.md) · [에이전트 흐름 Spec](docs/superpowers/specs/2026-12-04-system-health-agent-flow-design.md) · [기록](docs/runbook/deploy-history.md#2026-12-04-흐름도에서-foundry-에이전트-펼쳐-보기pr-71) |
| Azure SRE Agent | 별도 그룹 `rg-<env>-sre`의 SRE Agent IaC, 경보 자동 조사(Review)·일일 점검, `ops sre up/check/down`(PR #73) | [운영](docs/runbook/operate.md) · [기록](docs/runbook/deploy-history.md#2026-12-04-azure-sre-agent-추가pr-73) |
| APIM 콘텐츠 안전 한도 | 메시지 합계 6만 자 이하일 때만 `llm-content-safety` 실행, 초과 요청은 모델 배포 필터 `Microsoft.DefaultV2`만 적용해 심사 도우미 긴 자유 질문 차단 해소(PR #77) | [ADR-010](docs/adr/ADR-010-ai-gateway.md) · [기록](docs/runbook/deploy-history.md#2026-12-06-심사-도우미-this-question-cannot-be-answered-수정pr-77) |
| 감시 일지 연속 신호 | 감시 일지 신호 칩에 같은 신호 `N weeks in a row`(N주 연속), 열린 사건 머리말에 지속 신호·연속 주 수 표시(PR #79) | [기록](docs/runbook/deploy-history.md#2026-12-06-감시-일지-같은-신호-n주-연속-표시pr-79-콘솔만) |
| 발표 덱·데모 녹화 | 덱 35장 → 40장(본편 27·부록 13, 영문 콘솔 실제 화면·시스템 상태 장)(PR #81), 사후 모니터링 데모 영상 녹화 플레이북(PR #82), 개별 데모 녹화 가이드·Mapo Snack Box E2E 한글 자막 대본(PR #83) | [발표 스크립트](docs/deck/capstone.script.md) · [영상 녹화 플레이북](docs/demo/postloan-video-spec.md) · [녹화 가이드](docs/demo/recording/README.md) · [녹화 가이드 Spec](docs/superpowers/specs/2026-12-04-modular-demo-recording-guides-design.md) · [자막 Spec](docs/superpowers/specs/2026-12-06-snackbox-ko-subtitles-design.md) |
| 전체 리뷰 반영 | Container Apps `/healthz` 프로브 3종, CI ruff·`az bicep lint`·야간 `tests/infra`(PR #85), 주차 저장 etag 동시성(PR #86), 콘솔 언어 전환 405·KST 표시·데모 로그인 시도 제한(PR #87), 문서 정합성·배포 기록·ruff 수정(PR #84, #88\~89) | [기록](docs/runbook/deploy-history.md#2026-12-07-전체-리뷰-수정-배포pr-8487-프로비저닝-포함) |
| 영문 덱·비즈니스 케이스 | 발표 장표 영문판(PR #90), README·비즈니스 케이스를 "마켓 셀러 데이터로 심사한다" 논지와 네 가지 한계로 정렬(PR #91) | [영문 장표](docs/deck/capstone.en.pptx) · [비즈니스 케이스](docs/business-case.md) · [Spec](docs/superpowers/specs/2026-12-08-business-case-thesis-design.md) |
| Service Bus + ACA 런타임 | Durable Functions → Service Bus 큐·토픽 + Container Apps 워커 5개·`job-wake` 전환(2026-12-19 컷오버, Durable 349건 이전·smoke 34/34), pause 드레인·pause 중 동의 처리, 분석가 동시성 상한(R21), ACA Sandboxes 비교(기본 `foundry` 유지) | [ADR-014](docs/adr/ADR-014-servicebus-aca-runtime.md) · [Spec](docs/superpowers/specs/2026-12-18-durable-to-servicebus-aca-design.md) · [기록](docs/runbook/deploy-history.md#2026-12-19-durable--service-busaca-런타임-컷오버pr-132-308ebde) |
| 규칙 저장소 분리 | 신용 정책 룰셋을 Blob WORM(`rulesets`, 1825일, 기본 unlocked)과 App Configuration 포인터로 분리, 게시 전용 `job-rules`·`id-rules`, `ops rules publish/status`, 판정·콘솔·평가의 버전 추종(`RULES_STORE_ENABLED` 기본 꺼짐) | [Spec](docs/superpowers/specs/2026-12-22-rules-store-worm-appconfig-design.md) · [ADR-003 개정](docs/adr/ADR-003-deterministic-policy.md#2026-12-22-개정-규칙-저장소-분리) · [런북](docs/runbook/deploy.md#규칙-저장소blob-worm--app-configuration) |
| 규정 해설 검색 | 규칙 코드별 영어 해설(`manual-<버전>-r<N>.md`)을 WORM에 게시하고 AI Search `policy-manual`에 색인, 심사역 채팅이 판정에 걸린 규칙의 해설을 인용, `ops rules manual\|index`(2026-12-23 라이브 반영) | [Spec](docs/superpowers/specs/2026-12-22-policy-manual-search-design.md) · [ADR-015](docs/adr/ADR-015-policy-manual-search.md) · [런북](docs/runbook/deploy.md#규정-해설-최초-전환) · [배포 기록](docs/runbook/deploy-history.md#2026-12-23-규정-해설-하이브리드-검색-배포pr-165-00db5cd6) |
| Functions 제거·e2e 확인 | Functions·Durable 코드와 Bicep 제거, 시스템 상태 화면 Orchestrator를 `wk-*`·`job-wake` 기준으로, 경보 `alert-runtime-exceptions`로 교체(PR #136). 함수 앱·플랜·작업 허브 큐·테이블·Private DNS 등 남은 리소스 정리(PR #138). 콘솔 경유 대표 3건 e2e: 심사역 대기 72\~165초, 결정 반영 5초 안, 26주 재생 92\~206초 완료 | [정리 기록](docs/runbook/deploy-history.md#2026-12-19-functionsdurable-제거-배포와-남은-리소스-정리pr-136-082640b) · [e2e 기록](docs/runbook/deploy-history.md#2026-12-19-대표-케이스-콘솔-e2e-확인) |
| 워커 역할별 ID·리뷰 2차 | 워커 역할별 관리 ID·엔터티 범위 Service Bus RBAC(PR #141·#142), 콘솔 CSRF·조회 상한·인증서 범위 축소(PR #146), 단계 결과 선기록·원천 오류 본문 제거(PR #148), 사용량 비례 AI 미터를 고정비에서 분리(PR #150) | [RBAC 기록](docs/runbook/deploy-history.md#2026-12-20-워커-역할별-관리-id엔터티-범위-service-bus-rbac-배포pr-141142-7f7df3d) · [고정비 기록](docs/runbook/deploy-history.md#2026-12-20-고정비-산출-방식-변경app-gateway-정지pr-150-91973468) |
| 워커 데이터 평면 권한 | 워커 5개의 Cosmos 컨테이너·Blob·가명 키·Foundry·Sandbox 권한을 역할별 매트릭스(`infra/worker-data-grants.json`)로 분리(PR #170), `allowedAppIds` 축소·Cosmos 할당 조건부 배포·워커 403 경보(PR #172) | [Spec](docs/superpowers/specs/2026-12-23-worker-data-plane-rbac-design.md) · [후속 Spec](docs/superpowers/specs/2026-12-24-post-rbac-hardening-design.md) · [기록](docs/runbook/deploy-history.md#2026-12-24-워커-데이터-평면-권한-분리pr-170-b702043e) |
| 가드레일 보강 | 1단계 콘솔·동의 종료·자동 조정·규칙 무결성·오류 문자열(PR #179), 2단계 미수신 복구·규정 해설 manifest 대조·자유 질문 PII 가림 `mask_free_text`(PR #181), 미룬 세 건(PR #185), 대표 셀러 3건 신청\~26주 라이브 점검 | [Spec](docs/superpowers/specs/2026-12-24-guardrail-hardening-design.md) · [2단계 기록](docs/runbook/deploy-history.md#2026-12-25-가드레일-보강-2단계-배포pr-181-4e764d02) · [라이브 점검](docs/runbook/deploy-history.md#2026-12-25-라이브-시나리오-3건-점검신청사후-26주) |
| 측정 무결성 보정 | 주입 문구 전달 기록, 조기경보 본문 금지 표현 검사, 분류 `degraded` 집계, SLO1 실패 미도달 = 무한대로 과거 회차 재집계, 모델 비교 기준선을 `job-eval-e7rglss`로 이동(PR #194) | [Spec](docs/superpowers/specs/2026-12-28-measurement-integrity-design.md) · [기록](docs/runbook/deploy-history.md#2026-12-28-측정-무결성-보정d-묶음) |
| 운영 증거 마감 | 메시지를 일부러 잃게 한 실험으로 사후 재생 자동 복구 확인(job-wake 403을 `recover` 명령으로 해결), R21 상한 혼합 부하(SLO 둘 다 미달), 전환 뒤 7일 고정비 월 $1,072.48, SRE Agent 경보 조사 4건 중 3건 원인 적중(PR #195), 추심 메시지 유실 복구·DLQ 정리(PR #196) | [Spec](docs/superpowers/specs/2026-12-28-evidence-closure-design.md) · [재생 복구](docs/runbook/deploy-history.md#2026-12-28-사후-재생-자동-복구-배포) · [R21 부하](ops/reports/load-20261228143553/report.md) · [SRE 조사](ops/reports/sre-investigation-20261228/README.md) |
| 피치 장표·모델 조건 | 1219 스타일 피치 장표(PR #133), 기술 장표·평가표 보강(PR #160\~162, #175\~177), 영문판(PR #192), 검토 반영(PR #197\~198), ADR-002에 MVP Global Standard·운영 PTU 전환 조건 명시 | [피치 대본](docs/deck/capstone-pitch.script.md) · [ADR-002](docs/adr/ADR-002-model-deployment.md) |
