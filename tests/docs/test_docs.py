"""문서 허브 검사: 필수 문서, 상대 링크·앵커, 저장소 경로, 경로 표기."""
import re
from pathlib import Path
from urllib.parse import unquote

import pytest

ROOT = Path(__file__).resolve().parents[2]
REQUIRED_DOCS = [
    "docs/runbook/setup.md",
    "docs/runbook/deploy.md",
    "docs/runbook/operate.md",
    "docs/runbook/troubleshooting.md",
    "docs/runbook/deploy-history.md",
    "docs/architecture.md",
    "docs/agents.md",
    "docs/cost-model.md",
    "docs/limitations.md",
    "docs/evidence.md",
    "docs/adr/README.md",
    "docs/adr/ADR-001-orchestration.md",
    "docs/adr/ADR-002-model-deployment.md",
    "docs/adr/ADR-003-deterministic-policy.md",
    "docs/adr/ADR-004-private-network-deploy-window.md",
    "docs/adr/ADR-005-classification-model.md",
    "docs/adr/ADR-006-two-container-apps-environments.md",
    "docs/adr/ADR-007-demo-auth-mode.md",
    "docs/adr/ADR-008-vnet-jobs-for-eval-ops.md",
    "docs/adr/ADR-009-deletion-vs-explainability.md",
    "docs/adr/ADR-016-agent-egress-firewall.md",
    "docs/security/threat-model.md",
    "docs/demo/demo-script.md",
    "docs/demo/fallback.md",
    "docs/demo/rehearsal.md",
    "docs/demo/rehearsal-checklist.md",
]
ADR_SECTIONS = ("## 상태", "## 맥락", "## 결정", "## 검토한 대안", "## 결과", "## 재검토 조건", "## 근거")
FENCE = re.compile(r"```.*?```", re.S)
LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)\)")
REPO_PATH = re.compile(r"`((?:src|infra|ops/reports|eval/reports|tests|docs)/[^`\s]+)`")
BACKSLASH_PATH = re.compile(r"`(?:src|infra|ops|eval|tests|docs)\\")
PLACEHOLDER = re.compile(r"[<>*…{}]")
# 지난 ADR은 고치지 않는다. ADR-003이 근거로 든 KRW v4 규칙셋과 그 판정 테스트는 KRW 상품을 지우며 없어졌고,
# ADR-001·003·004가 근거로 든 Functions·Durable 파일은 ADR-014 전환 뒤 Task 17에서 지웠으므로 그 ADR에 한해 없어도 된다.
DURABLE = "src/orchestrator/journey/orchestration.py"
FUNCTIONS_BICEP = "infra/modules/functions.bicep"
FROZEN_ADR_MISSING_PATHS = {
    "docs/adr/ADR-001-orchestration.md": {
        DURABLE, FUNCTIONS_BICEP, "src/orchestrator/host.json", "src/orchestrator/function_app.py"},
    "docs/adr/ADR-003-deterministic-policy.md": {
        "src/policy/rulesets/v4.yaml", "tests/mockapis/test_policy_v4_sellers.py", DURABLE},
    "docs/adr/ADR-004-private-network-deploy-window.md": {FUNCTIONS_BICEP},
}


def hub_docs() -> list[Path]:
    docs = (ROOT / "docs").rglob("*.md")
    # superpowers: 설계·계획 작업 문서, diagrams: 그림 생성기 입력 spec(허브 문서 아님)
    skip = {"superpowers", "diagrams"}
    return [ROOT / "README.md", *sorted(p for p in docs if not skip & set(p.relative_to(ROOT / "docs").parts))]


def _text(doc: Path) -> str:
    return FENCE.sub("", doc.read_text(encoding="utf-8"))


def _id(doc: Path) -> str:
    return doc.relative_to(ROOT).as_posix()


def links(doc: Path) -> list[str]:
    out = []
    for target in LINK.findall(_text(doc)):
        if re.match(r"^[a-z][a-z0-9+.-]*:", target) or target.startswith("#"):
            continue
        out.append(unquote(target.split("#", 1)[0]))
    return out


@pytest.mark.parametrize("rel", REQUIRED_DOCS)
def test_required_doc_exists(rel):
    assert (ROOT / rel).is_file()


@pytest.mark.parametrize("doc", hub_docs(), ids=_id)
def test_relative_links_resolve(doc):
    broken = [t for t in links(doc) if not (doc.parent / t).resolve().exists()]
    assert broken == []


def _slug(heading: str) -> str:
    """GitHub 제목 앵커: 링크·코드 표시를 벗기고 소문자, 글자·숫자·`-`·`_`·공백만 남겨 공백을 `-`로."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading).replace("`", "").strip().lower()
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def anchors(doc: Path) -> set[str]:
    out, seen = set(), {}
    for heading in re.findall(r"^#{1,6}\s+(.+?)\s*#*$", _text(doc), re.M):
        slug = _slug(heading)
        n = seen.get(slug, 0)
        seen[slug] = n + 1
        out.add(slug if n == 0 else f"{slug}-{n}")
    return out


@pytest.mark.parametrize("doc", hub_docs(), ids=_id)
def test_anchor_links_resolve(doc):
    broken = []
    for target in LINK.findall(_text(doc)):
        path, sep, frag = target.partition("#")
        if not sep or re.match(r"^[a-z][a-z0-9+.-]*:", path):
            continue
        dest = (doc.parent / unquote(path)).resolve() if path else doc
        if dest.suffix == ".md" and dest.is_file() and unquote(frag).lower() not in anchors(dest):
            broken.append(target)
    assert broken == []


@pytest.mark.parametrize("doc", hub_docs(), ids=_id)
def test_repo_paths_exist(doc):
    missing = []
    for raw in REPO_PATH.findall(_text(doc)):
        path = re.sub(r":\d+(?:-\d+)?$", "", raw.split("#", 1)[0]).rstrip("/.,")
        if path in FROZEN_ADR_MISSING_PATHS.get(_id(doc), ()):
            continue
        if not PLACEHOLDER.search(path) and not (ROOT / path).exists():
            missing.append(raw)
    assert missing == []


@pytest.mark.parametrize("doc", hub_docs(), ids=_id)
def test_repo_paths_use_forward_slashes(doc):
    assert BACKSLASH_PATH.findall(_text(doc)) == []


@pytest.mark.parametrize("adr", sorted((ROOT / "docs" / "adr").glob("ADR-*.md")), ids=_id)
def test_adr_has_required_sections(adr):
    text = adr.read_text(encoding="utf-8")
    assert [s for s in ADR_SECTIONS if s not in text] == []


def test_adr_index_links_every_adr():
    index = ROOT / "docs" / "adr" / "README.md"
    linked = {(index.parent / t).resolve() for t in links(index)}
    assert {p.resolve() for p in (ROOT / "docs" / "adr").glob("ADR-*.md")} <= linked


def test_recording_index_links_every_clip():
    index = ROOT / "docs" / "demo" / "recording" / "README.md"
    assert index.is_file()
    linked = {(index.parent / t).resolve() for t in links(index)}
    assert {p.resolve() for p in index.parent.glob("clip-*.md")} <= linked


RECORDING_CLIPS = (
    "clip-01-live-apply-opportunity.md",
    "clip-02-hidden-risk.md",
    "clip-02b-dramatic-opportunity.md",
    "clip-03-postloan-collections-approval.md",
    "clip-04-agent-auto-send.md",
    "clip-05-consent-expiry-deletion.md",
)
RECORDING_CLIP_SECTIONS = (
    "## 1. 클립 개요",
    "## 2. 사전 조건 체크리스트",
    "## 3. 녹화 시작 상태",
    "## 4. 단계별 녹화 절차",
    "## 5. 화면 검증 체크포인트",
    "## 6. 녹화 후 정리 및 주의사항",
    "## 7. 막힐 때 대체 경로",
)


def test_recording_required_clips_exist():
    rec_dir = ROOT / "docs" / "demo" / "recording"
    missing = [name for name in RECORDING_CLIPS if not (rec_dir / name).is_file()]
    assert missing == []


@pytest.mark.parametrize("doc", sorted((ROOT / "docs" / "demo" / "recording").glob("clip-*.md")), ids=_id)
def test_recording_clip_has_required_sections(doc):
    headings = re.findall(r"^## .+$", _text(doc), re.M)
    assert headings == list(RECORDING_CLIP_SECTIONS)


def test_recording_safety_warnings_present():
    rec_dir = ROOT / "docs" / "demo" / "recording"
    for name in (
        "README.md",
        "clip-01-live-apply-opportunity.md",
        "clip-02b-dramatic-opportunity.md",
        "clip-03-postloan-collections-approval.md",
    ):
        assert "auto_adjust" in (rec_dir / name).read_text(encoding="utf-8"), name
    clip05 = (rec_dir / "clip-05-consent-expiry-deletion.md").read_text(encoding="utf-8")
    assert "L1" in clip05 and "A1" in clip05
    assert "Consent management" in clip05


@pytest.mark.parametrize("doc", sorted((ROOT / "docs" / "demo" / "recording").glob("*.md")), ids=_id)
def test_recording_docs_escape_range_tildes(doc):
    # 코드 블록·인라인 코드 밖의 같은 문단에 비이스케이프 ~ 가 2개 이상이면 GFM 취소선으로 깨진다.
    text = re.sub(r"`[^`]+`", "", _text(doc))
    bad = [
        para.splitlines()[0][:60]
        for para in re.split(r"\n\s*\n", text)
        if len(re.findall(r"(?<!\\)~", para)) >= 2
    ]
    assert bad == []


def test_readme_links_every_hub_doc():
    readme = ROOT / "README.md"
    linked = {(ROOT / t).resolve() for t in links(readme)}
    expected = {p.resolve() for p in hub_docs() if p.parent != ROOT and p.parent.name not in {"adr", "recording"}}
    expected.add((ROOT / "docs" / "adr" / "README.md").resolve())
    # 발표 자료의 내부 링크는 검사하지만 README에서 직접 연결할 필요는 없다.
    expected.difference_update(ROOT / rel for rel in (
        "docs/deck/capstone.script.md",
        "docs/demo/demo-script.md",
        "docs/demo/fallback.md",
        "docs/demo/rehearsal.md",
        "docs/demo/rehearsal-checklist.md",
    ))
    assert sorted(_id(p) for p in expected - linked) == []


def test_readme_is_an_entry_page():
    assert len((ROOT / "README.md").read_text(encoding="utf-8").splitlines()) <= 200


def test_business_case_loan_pnl_matches_calculator():
    from opsmetrics.loan_pnl import BASE, loan_pnl

    text = (ROOT / "docs" / "business-case.md").read_text(encoding="utf-8")
    assert "## 대출 건별 손익과 손익분기" in text
    section = text.split("## 대출 건별 손익과 손익분기", 1)[1].split("\n## ", 1)[0]
    r = loan_pnl(**BASE)
    for key in ("interest", "funding", "expected_loss", "contribution"):
        assert f"${round(r[key]):,}" in section, key
    assert f"${round(loan_pnl(**(BASE | {'months': 6}))['contribution']):,}" in section

def test_business_case_pilot_gates_are_measurable_and_disjoint():
    from opsmetrics.loan_pnl import BASE, TECH_USD, OFFICER_USD_PER_HOUR, loan_pnl

    text = (ROOT / "docs" / "business-case.md").read_text(encoding="utf-8")
    pnl = text.split("## 대출 건별 손익과 손익분기", 1)[1].split("\n## ", 1)[0]
    hours = (loan_pnl(**BASE)["contribution"] - TECH_USD) / OFFICER_USD_PER_HOUR
    assert "실행 건당 심사역 시간 예산" in pnl
    assert f"승인률 30%면 신청당 약 {hours * 0.3:.1f}시간" in pnl

    pilot = text.split("### 파일럿 요청과 계속/중단 기준", 1)[1].split("\n### ", 1)[0]
    from opsmetrics.fairness import DEFAULT_GAP_PP
    zero, shadow, expand, stop = (
        pilot.split(f"- **{k}:**", 1)[1].split("\n", 1)[0]
        for k in ("0단계 → 섀도", "섀도 → 제한 실행", "제한 실행 → 확대", "중단")
    )
    assert all(g in zero for g in ("G1", "G2", "G4", "G5")) and "합성" in zero
    assert "officer_pilot" in shadow and "승인률" in shadow and "G3" in shadow
    assert f"{DEFAULT_GAP_PP:g}%p" in shadow and "기존 심사" in shadow
    assert "기존 포트폴리오" in expand and "같은 경과월" in expand
    assert "실제 손실률로 다시 계산" not in expand
    assert "손실률 2배" not in stop and "리스크 책임자" in stop


def test_threat_model_pilot_gate_has_synthetic_phase():
    tm = (ROOT / "docs" / "security" / "threat-model.md").read_text(encoding="utf-8")
    gate = tm.split("**파일럿 전 관문(go/no-go).**", 1)[1].split("\n", 1)[0]
    assert "섀도 모드(결정에 쓰지 않음)로만 돈다" not in gate
    assert "합성" in gate and "G3" in gate
    lim = (ROOT / "docs" / "limitations.md").read_text(encoding="utf-8")
    g1 = lim.split("**파일럿 관문 G1**", 1)[1].split("\n", 1)[0]
    assert "섀도 모드로만 운영" not in g1 and "합성" in g1
    adr = (ROOT / "docs" / "adr" / "ADR-002-model-deployment.md").read_text(encoding="utf-8")
    assert "섀도 모드로만" not in adr and "합성 0단계" in adr


def test_business_case_pilot_budget_matches_calculator():
    from opsmetrics.loan_pnl import BASE, loan_pnl
    text = (ROOT / "docs" / "business-case.md").read_text(encoding="utf-8")
    pilot = text.split("### 파일럿 요청과 계속/중단 기준", 1)[1].split("\n### ", 1)[0]
    six = loan_pnl(**{**BASE, "months": 6})
    assert "$190" not in pilot
    assert f"약 ${round(1000 * (0.2430 + 0.3823))}" in pilot
    for v in (six["expected_loss"] * 300, six["funding"] * 300, six["contribution"]):
        assert f"${v:,.0f}" in pilot
    assert "기간 구성" in pilot
    officer = next(l for l in pilot.splitlines() if l.startswith("| 심사역 시간"))
    assert "첫 관문" not in officer and "섀도 → 제한 실행" in officer


def test_lead_time_path_formula_notes_stable_exception():
    skip = ("deck", "demo", "superpowers")
    docs = [ROOT / "README.md", *(p for p in (ROOT / "docs").rglob("*.md")
                                  if p.relative_to(ROOT / "docs").parts[0] not in skip)]
    for p in docs:
        for line in p.read_text(encoding="utf-8").splitlines():
            if "셀러 12 ×" in line or "12 usd-v2 sellers ×" in line or "셀러 12명 ×" in line:
                assert "stable은 0일만" in line or "stable only at day 0" in line, p.name


def test_credit_cost_per_loan_states_balance_basis():
    from opsmetrics.loan_pnl import BASE, loan_pnl
    text = (ROOT / "docs" / "business-case.md").read_text(encoding="utf-8")
    row = next(l for l in text.splitlines() if l.startswith("| 신용비용 100bp의 가치"))
    assert "$60" in row and "평균 잔액" in row
    assert f"약 ${round(loan_pnl(**BASE)['avg_balance'] * 0.01)}" in row
    assert "재현할 수 없" in text.split("판정은 5/21쌍", 1)[1].split("\n", 1)[0]

def test_threat_model_d3_names_every_waf_exclusion():
    bicep = (ROOT / "infra" / "modules" / "appgw.bicep").read_text(encoding="utf-8")
    block = bicep.split("var chatTextExclusion", 1)[1].split("\n]\n", 1)[0]
    ids = re.findall(r"ruleId: '(\d+)'", block)
    groups = re.findall(r"ruleGroupName: '([^']+)'", block)
    assert ids and groups
    threat = _text(ROOT / "docs" / "security" / "threat-model.md")
    row = next(l for l in threat.splitlines() if l.startswith("| D3 |"))
    for token in ids + groups:
        assert token in row, token
    assert "오탐 조정을 하지 않았다" not in row

def test_failure_domains_list_non_zone_redundant_platforms():
    modules = ROOT / "infra" / "modules"
    arch = _text(ROOT / "docs" / "architecture.md")
    section = arch.split("## 장애 도메인", 1)[1].split("\n## ", 1)[0]
    rows = {l.split("|")[1].strip(): l for l in section.splitlines() if l.startswith("| ")}
    expected = {
        "Container Apps 환경": ("aca-env.bicep", "zoneRedundant: false"),
        "Cosmos DB": ("cosmos.bicep", "isZoneRedundant: false"),
    }
    for label, (bicep, marker) in expected.items():
        if marker in (modules / bicep).read_text(encoding="utf-8"):
            assert label in rows, label
            assert f"infra/modules/{bicep}" in rows[label], label

def test_cost_model_declares_one_baseline_matching_summary():
    text = _text(ROOT / "docs" / "cost-model.md")
    declared = re.findall(r"비용 기준값은 [^\n$]*?\(\$(\d+\.\d+)\)", text)
    summary = re.search(r"^\| 건당 AI 비용 \| \*\*\$(\d+\.\d+)\*\*", text, re.M).group(1)
    assert declared == [summary]

def test_readme_fact_sources_are_repo_paths():
    readme = _text(ROOT / "README.md")
    mentions = re.findall(r"`([^`\s]*(?:spec\.md|facts\.json))`", readme)
    assert mentions
    for m in mentions:
        assert "/" in m and (ROOT / m).is_file(), m
