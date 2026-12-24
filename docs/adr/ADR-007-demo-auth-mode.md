# ADR-007: 데모 인증 모드(Easy Auth off + 고정 역할)

## 상태
채택(P4b, 2026-10-31~11-02) · as-built

## 맥락
상위 Spec §2.2·§4.2는 콘솔에 Entra ID 인증(Easy Auth)과 운영자 IP 허용을 둘 다 적용하고, 앱 역할(`CreditOfficer`·`CreditManager`·`Auditor`)로 권한을 나눈다(`docs/superpowers/specs/2026-10-31-agentic-cashflow-lending-design.md` §4.2). 실제 트리거는 테넌트 정책이 사용자 동의를 막아 로그인 시 "관리자 승인 필요"가 뜬 것이다(`docs/runbook/deploy-history.md:227`). Easy Auth 자체는 구성됐지만, 브라우저의 `새 신청` 제출(POST)이 앱에 도달하지 못하고 빈 403으로 끝나 데모 경로를 검증할 수 없었다(`docs/runbook/deploy-history.md:258-261`). 관리자 동의를 받거나 운영자 본인에게 위임 권한을 부여하기 전에는 평가 데모를 진행할 수 없었다.

## 결정
데모에서는 `CONSOLE_AUTH_ENABLED=false`(`infra/main.bicep` `consoleAuthEnabled`)로 Easy Auth를 끈다. 이때 Container App에 `CONSOLE_AUTH_MODE=demo`와 `CONSOLE_DEMO_ROLE`(기본 `CreditOfficer`) 환경 변수를 주입하고(`infra/resources.bicep:609`), 콘솔은 **고정 주체 `demo-operator`**로 동작한다(`src/console/adapters.py:229`). 운영자 IP 제한은 App Gateway WAF 사용자 지정 규칙이 맡는다([ADR-011](ADR-011-appgw-waf-entry.md)). Easy Auth 리디렉션 URI는 게이트웨이 이름이고, 게이트웨이 뒤에서 원래 호스트를 읽도록 Easy Auth `forwardProxy`(Custom, `X-Original-Host`)를 쓴다. Entra 앱 등록(`infra/modules/console-auth.bicep`, 역할 정의 포함)은 그대로 둬, 전환 시 `CONSOLE_AUTH_ENABLED=true`로 복원한다. 데모 모드에서 Easy Auth가 꺼져 운영자 IP에서 데모 로그인 화면으로 들어가야 함은 `src/ops/console_gate.py`가 검증한다(`/` → 같은 호스트 `/login` 303, `/login` 200).

데모 장면용으로 데모 모드에는 `CONSOLE_DEMO_LOGIN=true`가 함께 들어가 심사역 화면 앞에 로그인 화면(`/login`)을 둔다(2026-11-26, [설계](../superpowers/specs/2026-11-26-console-demo-login-design.md)). 아이디 `demo.officer`가 미리 입력돼 있고 서명 쿠키 `ama_demo_session`이 8시간 유지된다. 비밀번호는 처음(2026-11-26)에는 비어 있지만 않으면 통과했으나, 2026-11-27(`375b478`)부터 azd 환경 `CONSOLE_DEMO_PASSWORD`가 설정되면 Container App 비밀(`console-demo-password`)로 주입되고 콘솔이 `hmac.compare_digest`로 비교한다(`src/console/app.py`의 로그인 처리, `infra/resources.bicep`의 `secretEnv`). 2026-12-24부터 데모 모드에서 이 값은 필수다. 비어 있으면 `infra/main.bicep`이 배포를 거부하고(`fail()`), 그래도 비밀번호 없이 뜬 콘솔은 로그인과 심사역·고객 화면을 503으로 닫는다(fail-closed, 그 전에는 아무 비밀번호나 받았다). 같은 클라이언트(App Gateway 뒤에서는 `X-Forwarded-For` 첫 주소. 2026-12-20부터 게이트웨이 재작성 규칙 `client-ip`가 이 머리글을 게이트웨이가 본 클라이언트 주소로 덮어쓴다)가 10분에 10번 틀리면 그 동안 429로 막고(프로세스 메모리, 2026-12-07), 비밀번호를 바꾸면 이미 발급한 세션이 끝난다. 로그인 폼은 화면이 심은 쿠키(`ama_login_csrf`)에 묶인 토큰을 함께 보내야 하고(로그인 CSRF 방지), 로그아웃은 CSRF 토큰이 붙은 POST `/logout`만 받는다(2026-12-20). 사용자별 식별은 없다. **이것은 공유 비밀번호 하나일 뿐 인증이 아니다.** 결정 기록 주체는 그대로 `demo-operator`이다. 접근 차단은 WAF 운영자 IP 규칙이 맡고, 테스트 기간에 그 규칙을 끄면(`375b478`의 WAF 토글) 이 비밀번호가 유일한 앱 진입 통제가 된다. 고객 화면(`/borrower`·`/apply`)은 데모 모드에서 콘솔 역할을 묻지 않는다(Easy Auth 모드에서는 CreditOfficer·CreditManager만 대리 진입, 2026-12-04). 데모 로그인이 켜져 있으면 같은 데모 로그인 세션을 요구한다(`src/console/app.py`의 `customer`).

## 검토한 대안
| 대안 | 장점 | 기각 이유 |
|---|---|---|
| Entra Easy Auth 상시(Spec 원안) | 사용자 식별·역할 분리 | 테넌트가 사용자 동의를 막아 로그인 시 "관리자 승인 필요"·POST 403으로 데모 경로 검증 불가(`docs/runbook/deploy-history.md:227`·`:258-261`). 관리자 동의/위임 부여 전까지 진행 불가 |
| 인증 완전 제거 | 가장 단순 | WAF 운영자 IP 규칙마저 없으면 외부 노출. 전환 경로(앱 등록)도 사라짐 |
| 공유 비밀번호 폼 인증 | 로그인 흉내 | 역할 클레임·감사 식별이 없고 Easy Auth로 되돌릴 자산이 안 남음. (인증으로는 기각. 2026-11-26부터 데모 모드에 **장면용** 로그인 화면만 둔다: 결정 참고) |

## 결과
- 장점: 평가자가 계정 없이 운영자 IP에서 콘솔을 쓴다. 데모 로그인 화면으로 로그인·로그아웃 장면을 보여 줄 수 있다.
- 대가(보안): 모든 결정이 **고정 심사역 ID `demo-operator`로 기록**되므로(`src/console/adapters.py:412`, `docs/runbook/deploy-history.md:281`) 감사 추적에 실제 신원이 남지 않는다. 고정 `CreditOfficer` 데모 역할은 복원된 실명을 보고 대출을 승인할 수 있으며, 이를 막는 것은 **WAF 운영자 IP 규칙뿐**이다. 실데이터·실사용자에는 쓸 수 없다. `Auditor`로 설정하면 가명 읽기 전용 데모가 된다(`infra/main.bicep` `consoleDemoRole`).
- 대가(전환 비용): 복원은 환경 변수 한 개로 끝나지 않는다. `window open` → `deploy console` → `window close` 재배포(실측 4.0+4.2+4.3분 ≈ 12분, `docs/runbook/deploy-history.md:252`)와 기존 앱 등록(`docs/runbook/deploy-history.md:282`)이 필요하다. 게다가 테넌트가 사용자 동의를 막고 있으면 복원해도 처음과 같은 "관리자 승인 필요" 블록에 걸리므로, 관리자 동의 또는 운영자 위임 부여가 선행돼야 한다.

## 재검토 조건
- **실데이터·실사용자가 들어오면 즉시 Entra를 복원한다**: `CONSOLE_AUTH_ENABLED=true` + 재배포(`window open`→`deploy console`→`window close`) + 앱 등록(`infra/modules/console-auth.bicep`) + 테넌트 관리자 동의. 운영 전환 시 암시적 id_token 대신 비밀 또는 관리 ID 페더레이션(FIC) 기반 인증 코드 흐름으로 바꾼다.
- 다중 심사역·감사 추적이 필요해 고정 `demo-operator` 식별로는 부족할 때.

## 근거
- 구현: `infra/main.bicep`(`consoleAuthEnabled`·`consoleDemoRole`), `infra/resources.bicep:763`(`CONSOLE_AUTH_MODE`), `src/console/adapters.py:412`(`demo-operator`), `src/console/auth.py`·`src/console/app.py`(데모 로그인), `src/ops/console_gate.py`, `infra/modules/console-auth.bicep`, `infra/modules/appgw.bicep`. 결정 절의 `resources.bicep:609`·`adapters.py:229`는 작성 당시(각각 커밋 `10e1177e`·`bbe4699c`) 줄 번호다.
- 상위 Spec: `docs/superpowers/specs/2026-10-31-agentic-cashflow-lending-design.md` §4.2.
- 운영 전환 표: [../architecture.md](../architecture.md), 배경 [../runbook/deploy-history.md](../runbook/deploy-history.md).
