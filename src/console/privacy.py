"""콘솔의 동의·삭제 증명·이의제기 화면 데이터(P5b). 표시 라벨과 저장소 인터페이스."""

from typing import Any, Protocol

from agents.notices import DECISION_LABELS, RETAINED, REASON_LABELS, SCOPE_LABELS
from journey.models import CONSENT_PURPOSE

CONSENT_STATUS_LABELS = {
    "granted": "Active", "expired": "Expired", "revoked": "Revoked", "void": "Void", "purpose_ended": "Purpose ended",
}
# 동의 문서 purpose_end.purpose(목적이 끝난 까닭). 동의 문서의 purpose(동의 목적 문구)와 다르다.
PURPOSE_END_LABELS = {
    "declined": "Application declined",
    "closed_no_decision": "Closed without decision",
    "failed": "Processing failed",
    "loan_repaid": "Loan repaid",
}
GRIEVANCE_STATUS_LABELS = {
    "pending_officer": "Pending",
    "resolved_upheld": "Uphold original decision",
    "resolved_rereviewed": "Re-review complete",
}
OUTCOME_LABELS = {"uphold": "Uphold original decision", "rereview": "Re-review"}
NOTICE_LABELS = {"renewal": "Renewal notice", "deletion": "Deletion completed notice"}
ITEM_LABELS = {
    "raw_container": "Source data (Blob)",
    "consent_registry": "Consent registry",
    "conversation": "Foundry conversation",
    "container": "Code execution container",
    "sandbox": "Code execution sandbox",
}
# 콘솔이 보내는 데모 명령. 철회(revoke)는 고객 콘솔에서만 보낸다.
DEMO_ACTIONS = {"expire_now": "Expire now (demo)", "remind_now": "Send renewal notice (demo)"}
# 동의 목적은 저장된 데이터(journey.models.CONSENT_PURPOSE, 한국어)다. 화면에는 이 표시명으로 보인다.
PURPOSE_LABELS = {CONSENT_PURPOSE: "Working-capital loan underwriting"}
# 삭제 증명의 보존 메모는 저장된 문구다. 원문 전환 전에 저장된 증명은 한국어 메모를 담고 있으므로 영어 원문으로 돌려 번역한다.
RETAINED_NOTE_LABELS = {"심사 판단 기록(파생 지표와 근거 ID)": RETAINED}

LABEL_FILTERS = {
    "consent_status": CONSENT_STATUS_LABELS,
    "purpose_end_label": PURPOSE_END_LABELS,
    "grievance_status": GRIEVANCE_STATUS_LABELS,
    "outcome_label": OUTCOME_LABELS,
    "notice_label": NOTICE_LABELS,
    "item_label": ITEM_LABELS,
    "scope_label": SCOPE_LABELS,
    "reason_label": REASON_LABELS,
    "decision_label": DECISION_LABELS,
    "purpose_label": PURPOSE_LABELS,
    "retained_note": RETAINED_NOTE_LABELS,
}


class PrivacyStore(Protocol):
    def consents_for_applicant(self, applicant_id: str) -> list[dict[str, Any]]: ...

    def consents_for_application(self, application_id: str) -> list[dict[str, Any]]: ...

    def get_consent(self, consent_id: str) -> dict[str, Any] | None: ...

    def get_proof(self, consent_id: str) -> dict[str, Any] | None: ...

    def list_grievances(self, limit: int) -> list[dict[str, Any]]: ...

    def grievances_for_applicant(self, applicant_id: str) -> list[dict[str, Any]]: ...

    def get_grievance(self, application_id: str, grievance_id: str) -> dict[str, Any] | None: ...
