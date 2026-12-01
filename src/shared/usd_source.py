"""Native English USD source contracts; never deserialize legacy currency as cents."""

from datetime import date

from pydantic import Field, model_validator

from shared.contracts import Cents, PlatformCode, SchemaV1, StorePenalty, UsdProduct


class UsdProfile(UsdProduct):
    schema_version: SchemaV1 = "1"
    applicant_id: str = Field(min_length=1)
    business_name: str = Field(min_length=1)
    business_reg_no: str = Field(pattern=r"^\d{3}-\d{2}-\d{5}$")
    representative_name: str = Field(min_length=1)
    industry: str
    region: str
    business_age_months: int = Field(ge=0)


class UsdTaxFiling(UsdProduct):
    period_start: date
    period_end: date
    declared_revenue_cents: Cents


class UsdSettlement(UsdProduct):
    settled_on: date
    platform_code: PlatformCode
    gross_cents: Cents
    fee_cents: Cents
    deduction_cents: Cents = 0
    held_cents: Cents = 0
    released_cents: Cents = 0
    net_cents: Cents

    @model_validator(mode="after")
    def _net(self):
        if self.net_cents != (self.gross_cents - self.fee_cents - self.deduction_cents
                              - self.held_cents + self.released_cents):
            raise ValueError("Settlement gross less fees, deductions and holds plus releases must equal net")
        return self


class UsdOrderDay(UsdProduct):
    order_on: date
    platform_code: PlatformCode
    gross_cents: Cents
    returns_cents: Cents


class UsdStorePlatform(UsdProduct):
    platform_code: PlatformCode
    opened_on: date
    rating: float = Field(ge=1, le=5)
    review_count: int = Field(ge=0)
    gross_90d_cents: Cents
    return_90d_cents: Cents
    cancel_90d_cents: Cents
    pending_settlement_cents: Cents
    orders_90d: int = Field(default=0, ge=0)
    seller_grade: str | None = None
    assigned_pending_cents: Cents = 0
    late_shipment_orders_90d: int | None = Field(default=None, ge=0)  # None: 옛 응답(지표 없음)


class UsdPgFlow(UsdProduct):
    settlements: tuple[UsdSettlement, ...]
    orders: tuple[UsdOrderDay, ...]
    prior_year_orders: tuple[UsdOrderDay, ...] = ()  # default keeps old payloads valid


class UsdMarketplace(UsdProduct):
    as_of: date
    platforms: tuple[UsdStorePlatform, ...]
    penalties: tuple[StorePenalty, ...]


GRADES = ("Standard", "Silver", "Gold", "Premium")  # seller grades, lowest first


class UsdMarketWeek(UsdProduct):
    """한 플랫폼의 한 주(월~일) 마켓 스냅샷. 사후 모니터링 재생용."""

    week_end: date
    platform_code: PlatformCode
    orders: int = Field(ge=0)
    gross_cents: Cents
    cancel_cents: Cents
    returns_cents: Cents = 0  # 그 주 주문 반품 합. 기본값은 옛 스냅샷 호환용
    rating: float = Field(ge=1, le=5)
    seller_grade: str
    pending_settlement_cents: Cents
    penalties: tuple[StorePenalty, ...] = ()


class UsdMarketFlow(UsdProduct):
    weeks: tuple[UsdMarketWeek, ...]
