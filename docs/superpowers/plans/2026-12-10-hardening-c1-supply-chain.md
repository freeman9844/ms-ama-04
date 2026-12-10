# 묶음 C1 공급망 보강 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** CI 액션·베이스 이미지를 불변 참조로 고정하고, Dependabot으로 갱신하며, CI에서 이미지를 빌드·스캔한다.

**Architecture:** 고정 규칙은 `tests/ci/test_supply_chain.py`가 저장소 파일을 읽어 강제한다(새 액션·Dockerfile이 고정 없이 들어오면 pytest가 실패). 갱신은 `.github/dependabot.yml`, 스캔은 새 워크플로 `.github/workflows/images.yml`이 맡는다.

**Tech Stack:** GitHub Actions, Dependabot, Docker, Trivy, pytest.

**Spec:** `docs/superpowers/specs/2026-12-10-hardening-c-design.md`(C1 절)

## Global Constraints

- 액션 참조는 40자 커밋 SHA + 줄 끝 `# vX.Y.Z` 주석.
- 베이스 이미지는 `mcr.microsoft.com/azurelinux/base/python:3.12@sha256:<digest>`(태그 유지 + digest).
- Trivy: 수정판이 있는 CRITICAL·HIGH만 실패(`ignore-unfixed: true`, `severity: CRITICAL,HIGH`, `exit-code: 1`).
- 새 워크플로는 `permissions: contents: read`, `persist-credentials: false`, 비밀 사용 없음.
- 코드·인프라·운영 이미지 내용은 바꾸지 않는다(Trivy 수정으로 패키지 버전을 올리는 경우만 예외, Task 3 Step 4).

## 확인해 둔 값(2026-12-10)

| 참조 | 고정 값 |
|---|---|
| `actions/checkout` v4.4.0 | `11d5960a326750d5838078e36cf38b85af677262` |
| `actions/setup-python` v5.6.0 | `a26af69be951a213d495a4c3e4e4022e16d87065` |
| `actions/configure-pages` v5.0.0 | `983d7736d9b0ae728b81ab479565c72886d7745b` |
| `actions/jekyll-build-pages` v1.0.13 | `44a6e6beabd48582f863aeeb6cb2151cc1716697` |
| `actions/upload-pages-artifact` v3.0.1 | `56afc609e74202658d3ffba0e8f6dda462b719fa` |
| `actions/deploy-pages` v4.0.5 | `d6db90164ac5ed86f2b6aed7e0febac5b3c0c03e` |
| `aquasecurity/trivy-action` v0.36.0(불변 릴리스, 2026-03 태그 탈취 사고 이후 발행) | `ed142fd0673e97e23eac54620cfb913e5ce36c25`, 입력 `version: v0.70.0`(액션 기본값을 명시) |
| `azurelinux/base/python:3.12`(매니페스트 목록) | `sha256:1c2474330800aa8e2d29a823d4efbf55100360284a5823dd5fd74a14c10d6c37` |

실행 시작 때 `gh api repos/<owner>/<repo>/commits/<tag> --jq .sha`로 SHA가 바뀌지 않았는지 한 번 확인한다. 다르면 Ruling으로 기록하고 새 값을 쓴다.

Dockerfile 5개: `src/console/Dockerfile`, `src/evals/Dockerfile`, `src/mockapis/Dockerfile`, `src/policy/Dockerfile`, `src/ops/Dockerfile.purge`. 빌드 컨텍스트는 모두 저장소 루트.

## Review Focus

1. 재사용 액션(`./...`)이나 `docker://` 참조가 생기면 SHA 규칙에서 오탐 → 테스트는 `uses:` 값이 `./`로 시작하면 건너뛴다.
2. Dockerfile 안 두 번째 `FROM`(다단계)이 고정 없이 들어옴 → 테스트는 모든 `FROM` 줄을 본다.
3. 새 Dockerfile을 추가하고 `images.yml` 행렬·Dependabot 디렉터리에 빠뜨림 → 테스트가 저장소의 Dockerfile 목록과 둘을 대조.
4. 첫 Trivy 실행에서 기존 취약점으로 CI가 빨갛게 됨 → Task 3 Step 4의 처리 순서를 따른다.
5. Dependabot docker가 `Dockerfile.purge` 이름을 못 찾음 → 첫 실행 뒤 Dependabot 로그(Insights → Dependency graph → Dependabot)에서 확인하고 결과를 PR 본문에 적는다.

---

### Task 1: 액션 SHA·베이스 이미지 digest 고정

**Files:**
- Create: `tests/ci/test_supply_chain.py`
- Modify: `.github/workflows/tests.yml`, `.github/workflows/infra-tests.yml`, `.github/workflows/blog-pages.yml`, Dockerfile 5개

**Interfaces:**
- Produces: `tests/ci/test_supply_chain.py`의 `ROOT: Path`, `dockerfiles() -> list[Path]`(저장소 루트 기준, `.venv`·`.worktrees`·`node_modules` 제외, 이름에 `Dockerfile` 포함) — Task 2·3이 재사용.

- [ ] **Step 1: 실패하는 테스트를 쓴다**
  - `test_workflow_actions_pinned_to_sha`: `.github/workflows/*.yml`의 모든 `uses:` 값이 `./`로 시작하지 않으면 `^[\w.-]+/[\w./-]+@[0-9a-f]{40}$`에 맞고 같은 줄에 `# v`가 있다. 실패 메시지에 파일·값.
  - `test_dockerfile_base_images_pinned_to_digest`: 모든 Dockerfile의 모든 `FROM` 줄 이미지가 `@sha256:[0-9a-f]{64}`를 가진다.
- [ ] **Step 2: 실패 확인** — `pytest tests/ci -q -p no:cacheprovider` → 두 테스트 FAIL(`@v4`, digest 없음).
- [ ] **Step 3: 고정한다** — 위 표의 SHA·digest로 바꾼다. 주석은 표의 버전(`# v4.4.0`).
- [ ] **Step 4: 통과 확인** — 같은 명령 → PASS. `ruff check tests/ci` 통과.
- [ ] **Step 5: 커밋** — `ci: 액션을 커밋 SHA로, 베이스 이미지를 digest로 고정`

### Task 2: Dependabot

**Files:**
- Create: `.github/dependabot.yml`
- Modify: `tests/ci/test_supply_chain.py`

**Interfaces:**
- Consumes: Task 1의 `dockerfiles()`.

- [ ] **Step 1: 실패하는 테스트** — `test_dependabot_covers_all_manifests`: YAML(`yaml.safe_load`, `pyyaml`은 이미 `pyproject.toml:14` 의존성)에서 `package-ecosystem`별 `directories` 합집합이
  - `pip` ⊇ {`/`, `/src/orchestrator`}
  - `docker` ⊇ `dockerfiles()`의 부모 디렉터리 전부(`/src/console` 등)
  - `github-actions` ⊇ {`/`}
- [ ] **Step 2: 실패 확인** — 파일 없음으로 FAIL.
- [ ] **Step 3: `.github/dependabot.yml` 작성** — `version: 2`, 세 생태계, `schedule.interval: weekly`, `day: monday`, `timezone: Asia/Seoul`, 생태계별 `groups`(`patterns: ["*"]`) 하나, `open-pull-requests-limit: 5`.
- [ ] **Step 4: 통과 확인** — `pytest tests/ci -q -p no:cacheprovider` → PASS.
- [ ] **Step 5: 커밋** — `ci: Dependabot으로 pip·docker·actions 주간 갱신`

### Task 3: 이미지 빌드·Trivy 스캔 워크플로

**Files:**
- Create: `.github/workflows/images.yml`
- Modify: `tests/ci/test_supply_chain.py`, `docs/security/threat-model.md`(STRIDE 표에 T3 행)
- Create(필요할 때만): `.trivyignore`

**Interfaces:**
- Consumes: Task 1의 `dockerfiles()`.

- [ ] **Step 1: 실패하는 테스트** — `test_image_scan_matrix_covers_all_dockerfiles`: `yaml.safe_load`로 읽은 `images.yml`의 `jobs.scan.strategy.matrix.dockerfile` 목록 == `dockerfiles()`의 저장소 상대 POSIX 경로 집합.
- [ ] **Step 2: 실패 확인** — 파일 없음으로 FAIL.
- [ ] **Step 3: `images.yml` 작성**
  - 트리거: `pull_request`(paths: `src/**`, `requirements*.txt`, `.github/workflows/images.yml`, `.trivyignore`), `push` main, `schedule` 매주 월 18:00 UTC, `workflow_dispatch`.
  - 잡 `scan`: 행렬 `dockerfile`, `fail-fast: false`, `timeout-minutes: 20`. checkout(SHA 고정) → `docker build -f ${{ matrix.dockerfile }} -t scan:${{ github.sha }} .` → trivy-action(표의 SHA, `image-ref`, `severity`, `ignore-unfixed`, `exit-code`, `vuln-type: os,library`, `version: v0.70.0`, `.trivyignore`가 있으면 `trivyignores`).
  - 맨 위 주석 두 줄: 무엇을 막는지, 비밀을 쓰지 않는다는 것.
- [ ] **Step 4: 통과 확인·첫 실행** — `pytest tests/ci -q -p no:cacheprovider` PASS. 푸시 뒤 PR의 `scan` 결과를 읽는다. 실패한 취약점은 이 순서로 처리하고 각각 Ruling으로 남긴다: (1) 해당 `requirements*.txt` 핀을 수정판으로 올리고 그 서비스 테스트를 돌린다 (2) OS 패키지면 digest 갱신 (3) 둘 다 안 되면 `.trivyignore`에 CVE ID와 사유·검토일 주석.
- [ ] **Step 5: 위협 모델 T3 행** — T2 아래: `| T3 | Tampering | 의존성·베이스 이미지·CI 액션 변조(공급망) | 빌드·CI | pip는 `==` 고정, 베이스 이미지는 digest, 액션은 커밋 SHA로 고정하고 Dependabot이 주간 갱신 PR을 연다. 이미지는 CI에서 빌드해 Trivy로 스캔(수정판 있는 CRITICAL·HIGH 실패). CI 잡은 읽기 권한만, 비밀 없음 | `tests/ci/test_supply_chain.py`, `.github/dependabot.yml`, `.github/workflows/images.yml` | 검증 |`. `pytest tests/docs -q -p no:cacheprovider` 통과.
- [ ] **Step 6: 커밋** — `ci: 이미지 빌드·Trivy 스캔 워크플로와 위협 모델 T3`
