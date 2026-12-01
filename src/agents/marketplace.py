"""마켓 셀러 지표(스펙 4.2). 플랫폼별 성과·제재 이력에서 결정적 코드만 지표를 만든다."""

from datetime import date

from shared.contracts import USD_V1
from shared.usd_source import UsdMarketplace

FLAG_MARKETPLACE_UNAVAILABLE = "marketplace_unavailable"


def _tenure_months(opened_on: date, as_of: date) -> int:
    months = (as_of.year - opened_on.year) * 12 + as_of.month - opened_on.month
    return max(0, months - 1 if as_of.day < opened_on.day else months)


def store_summary(store: UsdMarketplace | None, as_of: date) -> dict:
    """키: available, 상품 태그, as_of, platforms[...], penalties[{platform,occurred_on,kind}], mkt_* 지표 7개.

    자료가 없거나 플랫폼이 0개면 {"available": False}다."""
    if store is None or not store.platforms:
        return {"available": False}
    platforms = store.platforms
    reviews = sum(p.review_count for p in platforms)
    rating = (
        sum(p.rating * p.review_count for p in platforms) / reviews
        if reviews else sum(p.rating for p in platforms) / len(platforms)
    )
    def money(p, field):
        return getattr(p, f"{field}_cents")
    gross = sum(money(p, "gross_90d") for p in platforms)
    suspensions = [p.occurred_on for p in store.penalties if p.kind == "suspension" and p.occurred_on <= as_of]
    return {
        "available": True,
        **USD_V1.model_dump(),
        "as_of": as_of.isoformat(),
        "platforms": [
            {"platform": p.platform_code, "opened_on": p.opened_on.isoformat(), "rating": p.rating,
             "review_count": p.review_count, "gross_90d_cents": money(p, "gross_90d"),
             "return_rate_90d": round(money(p, "return_90d") / money(p, "gross_90d"), 4) if money(p, "gross_90d") else None,
             "cancel_rate_90d": round(money(p, "cancel_90d") / money(p, "gross_90d"), 4) if money(p, "gross_90d") else None,
             "pending_settlement_cents": money(p, "pending_settlement"),
             "orders_90d": p.orders_90d, "seller_grade": p.seller_grade,
             "late_shipment_rate_90d": (round(p.late_shipment_orders_90d / p.orders_90d, 4)
                                        if p.late_shipment_orders_90d is not None and p.orders_90d else None),
             "assigned_pending_cents": money(p, "assigned_pending")}
            for p in platforms
        ],
        "penalties": [{"platform": p.platform, "occurred_on": p.occurred_on.isoformat(), "kind": p.kind}
                      for p in store.penalties],
        "mkt_tenure_months": _tenure_months(min(p.opened_on for p in platforms), as_of),
        "mkt_rating": round(rating, 2),
        "mkt_review_count": reviews,
        "mkt_return_rate_90d": round(sum(money(p, "return_90d") for p in platforms) / gross, 4) if gross else None,
        "mkt_cancel_rate_90d": round(sum(money(p, "cancel_90d") for p in platforms) / gross, 4) if gross else None,
        "mkt_days_since_suspension": (as_of - max(suspensions)).days if suspensions else None,
        "mkt_pending_settlement_cents": max(
            0, sum(money(p, "pending_settlement") - money(p, "assigned_pending") for p in platforms)),
    }

