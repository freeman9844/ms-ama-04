"""신청 상태·플래그 라벨과 종결 상태. app(라우트)·dashboard(집계)·assessment(상세 패널)가 함께 쓴다."""

TERMINAL = frozenset({"approved", "conditionally_approved", "declined", "closed_no_decision", "withdrawn", "failed"})
STATUS_LABELS = {
    "received": "Received",
    "consent_granted": "Consent given",
    "data_assembled": "Data collection",
    "data_incomplete": "Insufficient data",
    "underwritten": "Underwriting metrics",
    "assessed": "Agent assessment",
    "awaiting_officer": "Awaiting officer",
    "escalated": "SLA breached",
    "approved": "Approved",
    "conditionally_approved": "Conditionally approved",
    "declined": "Declined",
    "closed_no_decision": "Closed undecided",
    "withdrawn": "Closed (revoked)",
    "failed": "Failed",
}
FLAG_LABELS = {
    "high_cost_lender_detected": "High-interest lender transactions detected",
    "data_incomplete": "Insufficient data",
    "policy_unavailable": "No policy engine response",
    "assessment_unavailable": "No agent assessment",
    "review_not_passed": "Reviewer agent did not pass",
    "agent_fallback": "Agent fallback path used",
    "agent_assessment_mismatch": "Data-collection agent report does not match code verification",
    "monitoring_unavailable": "Post-loan monitoring failed to start",
    "pg_ledger_unavailable": "Settlement ledger damaged (settlement metrics excluded)",
    "marketplace_unavailable": "Marketplace performance data damaged (seller metrics excluded)",
}
