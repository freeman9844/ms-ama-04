"""Portfolio predicates shared by paged queries; point reads use the stored contract."""

from shared.contracts import USD_V1


def portfolio_sql(*, cents: str | None = None) -> str:
    conditions = [f"c.{k} = '{v}'" for k, v in USD_V1.model_dump().items()]
    if cents:
        conditions.append(f"IS_NUMBER(c.{cents})")
    return "(" + " AND ".join(conditions) + ")"


def in_portfolio(doc: dict) -> bool:
    return all(doc.get(k) == v for k, v in USD_V1.model_dump().items())
