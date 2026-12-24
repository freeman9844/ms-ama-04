"""버전드 YAML 정책 규칙 모델과 로더."""

import hashlib
import json
import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from shared.contracts import MKT_FEATURES, MonitorMetric, UsdCashFlowFeatures, UsdRulesVersion

_USD_RULES_RE = re.compile(r"usd-v\d+")

RESERVED_CODES = frozenset({"R900", "R901"})
# 상환 능력(R002)과 플랫폼 제재(R003)는 셀러 평판으로 덮지 않는다.
NON_SUBSTITUTABLE = frozenset({"R002", "R003"}) | RESERVED_CODES
RULESETS_DIR = Path(__file__).parent / "rulesets"

FeatureName = Literal[
    *MKT_FEATURES,
    "months_of_history",
    "dscr",
    "cash_buffer_days",
    "revenue_volatility",
    "tax_bank_match_ratio",
    "business_age_months",
    "high_cost_lender_count",
    "revenue_trend_ratio",
    "pg_top_platform_share",
    "pg_reconciliation_ratio",
    "pg_cash_conversion_days",
    "pg_advance_suspected_count",
    "pg_offset_rate_trend_pp",
]
Op = Literal["lt", "le", "gt", "ge"]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Condition(_Model):
    code: str = Field(pattern=r"^R\d{3}$")
    message: str = Field(min_length=1)
    field: FeatureName
    op: Op
    threshold: float


class RateBand(_Model):
    band: str = Field(min_length=1)
    min_dscr: float = Field(ge=0)


class SubCondition(_Model):
    field: FeatureName
    op: Op
    threshold: float


class Monitor(_Model):
    """대체 규칙을 운영에서 감시하는 지표. feature는 recon_ratio처럼 특징 하나를 읽을 때만 쓴다."""
    metric: MonitorMetric
    feature: FeatureName | None = None
    floor: float


class Substitution(_Model):
    code: str = Field(pattern=r"^S\d{3}$")
    message: str = Field(min_length=1)
    replaces: str = Field(pattern=r"^R\d{3}$")
    outcome: Literal["refer", "pass"]
    when: tuple[SubCondition, ...] = Field(min_length=1)
    monitor: Monitor | None = None


class UsdLimits(_Model):
    min_amount_cents: int = Field(gt=0)
    max_amount_cents: int = Field(gt=0)
    limit_unit_cents: int = Field(gt=0)
    inflow_multiplier: float = Field(gt=0)


class UsdBoost(_Model):
    pending_settlement_ratio: float = Field(gt=0, le=1)
    substituted_max_amount_cents: int = Field(gt=0)


class UsdRuleSet(_Model):
    version: UsdRulesVersion
    product: UsdLimits
    knockouts: tuple[Condition, ...]
    refers: tuple[Condition, ...]
    rate_bands: tuple[RateBand, ...] = Field(min_length=1)
    substitutions: tuple[Substitution, ...] = ()
    limit_boost: UsdBoost
    # 대안 데이터(PG·마켓) 지표. 있으면 은행 거래만 본 비교 판정(cash_only)이 이 목록을 지운다.
    alt_data_features: tuple[str, ...] | None = None

    @model_validator(mode="after")
    def _consistency(self) -> "UsdRuleSet":
        codes = [c.code for c in (*self.knockouts, *self.refers)]
        if len(codes) != len(set(codes)):
            raise ValueError("규칙 코드가 중복되었다")
        if RESERVED_CODES & set(codes):
            raise ValueError("R900/R901은 엔진 예약 코드다")
        mins = [b.min_dscr for b in self.rate_bands]
        if any(a <= b for a, b in zip(mins, mins[1:])):
            raise ValueError("rate_bands는 min_dscr 기준 엄격한 내림차순이어야 한다")
        self._check_substitutions({c.code for c in self.knockouts}, set(codes))
        return self

    def _check_substitutions(self, knockout_codes: set[str], rule_codes: set[str]) -> None:
        sub_codes = [s.code for s in self.substitutions]
        if len(sub_codes) != len(set(sub_codes)):
            raise ValueError("대체 코드가 중복되었다")
        targets = [s.replaces for s in self.substitutions]
        if len(targets) != len(set(targets)):
            raise ValueError("한 규칙을 두 대체가 겨냥한다")
        for s in self.substitutions:
            if s.replaces not in rule_codes:
                raise ValueError(f"{s.code}: replaces {s.replaces}는 이 규칙셋의 탈락·회부 규칙이 아니다")
            if s.replaces in NON_SUBSTITUTABLE:
                raise ValueError(f"{s.code}: {s.replaces}는 대체할 수 없다")
            if s.replaces in knockout_codes and s.outcome != "refer":
                raise ValueError(f"{s.code}: 탈락 규칙의 대체는 refer만 가능하다")

    @model_validator(mode="after")
    def _alt_data_are_optional_usd_fields(self) -> "UsdRuleSet":
        fields = UsdCashFlowFeatures.model_fields
        for name in self.alt_data_features or ():
            if name not in fields or fields[name].is_required() or fields[name].default is not None:
                raise ValueError(f"alt_data_features: {name}는 UsdCashFlowFeatures의 선택(None 허용) 필드가 아니다")
        return self


def parse_rules(data: bytes) -> UsdRuleSet:
    """YAML 바이트를 규칙셋으로 검증한다. 형식이 틀리면 ValidationError."""
    return UsdRuleSet.model_validate(yaml.safe_load(data))


def rules_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def published_hashes() -> dict[str, str]:
    """이미지에 박힌 게시 해시 목록(`published.json`): 버전 → YAML 바이트의 sha256."""
    return json.loads((RULESETS_DIR / "published.json").read_text(encoding="utf-8"))


def load_rules(version: str) -> UsdRuleSet:
    """USD 규정 버전(`usd-v<N>`)의 동봉 규칙을 읽는다. 패턴 불일치면 ValueError, 파일이 없으면 FileNotFoundError."""
    if not is_usd_rules(version):
        raise ValueError(f"unsupported rules version: {version}")
    return parse_rules((RULESETS_DIR / f"{version}.yaml").read_bytes())


def bundled_versions() -> tuple[str, ...]:
    """이미지에 동봉된 규정 버전(rulesets 디렉터리의 `usd-v*.yaml`), 정렬."""
    return tuple(sorted(p.stem for p in RULESETS_DIR.glob("usd-v*.yaml")))


def rules_for_version(version: object) -> UsdRuleSet | None:
    """판정에 적힌 규정 버전의 규칙을 돌려준다. 모르는 버전이면 None, 무결성 불일치면 `RulesIntegrityError`.
    규칙 저장소(`policy.store`)에 위임한다."""
    from policy.store import default_store

    return default_store().for_version(version)


# 동봉 모드의 상품 버전 → 새 신청을 판정하는 현행 규정 버전. 저장된 판정은 자기 rules_version으로 다시 설명한다.
USD_CURRENT_RULES: dict[str, str] = {"usd-v1": "usd-v2"}


def is_usd_rules(version: object) -> bool:
    return isinstance(version, str) and _USD_RULES_RE.fullmatch(version) is not None


def current_usd_rules(product_version: str) -> UsdRuleSet:
    """USD 상품 버전의 현행 규칙. 모르는 상품 버전이거나 USD 규정이 아니면 ValueError.

    규칙 저장소를 읽지 못하면 마지막 정상본을 마지막 정상 확인 뒤 15분(`RULES_MAX_STALE_S`)까지만 쓰고, 그 뒤나 첫 읽기 실패면
    `RulesUnavailable`이 난다. 내용·포인터 해시가 게시 기록과 다르면 `rules_integrity_failed` 로그를 남기고 이전 정상본으로
    돌아가지 않고 `RulesIntegrityError`(`RulesUnavailable`의 하위 클래스)를 올린다.
    """
    from policy.store import default_store

    return default_store().current(product_version)
