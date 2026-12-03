from datetime import date

import pytest

from agents.collections import message_issues
from agents.escalation import auto_adjust_message, auto_contact, next_stage, plan_link, sim_now, stage_message


@pytest.mark.parametrize("sev, esc, expected", [
    (["high"], {}, 1),
    (["medium", "high"], {}, 1),
    (["high", "high"], {"stage1": {"status": "sent"}}, 2),
    (["high", "medium", "high"], {"stage1": {"status": "sent"}}, None),
    (["high", "high", "high"], {"stage1": {}, "stage2": {"status": "deferred"}}, None),
    (["high", "high"], {"stage1": {"status": "deferred"}}, 2),
    (["medium"], {}, None),
    (["high"], {"stage1": None, "stage2": None}, 1),
])
def test_next_stage(sev, esc, expected):
    assert next_stage(sev, esc) == expected


H3 = ["high", "high", "high"]
USED = {"stage1": {"status": "sent"}, "stage2": {"status": "sent"}}


@pytest.mark.parametrize("sev, esc, on, expected", [
    (H3, USED, True, 3),
    (H3, USED, False, None),
    (["high", "medium", "high"], USED, True, None),
    (H3, {"stage1": {}, "stage2": {"status": "skipped", "reason": "no_options"}}, True, 3),
    (H3, {**USED, "stage3": {"status": "sent"}}, True, None),
    (H3, {"stage1": {}, "stage2": {}}, True, 3),          # 옛 문서: stage3 키 없음
    (["high", "high"], {"stage1": {}}, True, 2),          # 2단계는 동의와 무관하게 같은 조건
])
def test_next_stage_auto_adjust(sev, esc, on, expected):
    assert next_stage(sev, esc, auto_adjust=on) == expected


def test_auto_messages_pass_policy_and_name_dates():
    move_b = [{"key": "i2", "due_on": "2026-12-02", "amount_cents": 117_000},
              {"key": "i3", "due_on": "2027-01-02", "amount_cents": 117_000}]
    move_a = [{"key": "i2", "due_on": "2026-12-08", "amount_cents": 117_000},
              {"key": "i3", "due_on": "2027-01-08", "amount_cents": 117_000}]
    sid, text = auto_adjust_message("move", before=move_b, after=move_a, link="/borrower/s/plans")
    assert sid == "auto_move_notice" and message_issues(text) == []
    assert "2026-12-02" in text and "2026-12-08" in text and "$1,170.00" in text and "/borrower/s/plans" in text
    assert "is now due 2026-12-08, and 1 later installment also moved. " in text
    split_b = [{"key": "i3", "due_on": "2027-01-04", "amount_cents": 117_001}]
    split_a = [{"key": "i3p1", "due_on": "2027-01-04", "amount_cents": 58_500},
               {"key": "i3p2", "due_on": "2027-01-19", "amount_cents": 58_501}]
    sid, text = auto_adjust_message("split", before=split_b, after=split_a, link="/borrower/s/plans")
    assert sid == "auto_split_notice" and message_issues(text) == []
    for s in ("2027-01-04", "2027-01-19", "$585.00", "$585.01", "/borrower/s/plans"):
        assert s in text
    with pytest.raises(ValueError):
        auto_adjust_message("keep", before=[], after=[], link="x")


# 신청인 ID 최대 64자(journey.models)와 넉넉한 최악 금액·회차 수에서도 문구 길이 정책을 지킨다.
_BIG = {"due_on": "2027-12-31", "amount_cents": 99_999_999}


@pytest.mark.parametrize("option, before, after", [
    ("move", [{"key": f"i{n}", **_BIG} for n in range(100)], [{"key": "i0", **_BIG}]),
    ("split", [{"key": "i3", **_BIG}], [{"key": "i3p1", **_BIG}, {"key": "i3p2", **_BIG}]),
])
def test_auto_messages_fit_with_longest_link(option, before, after):
    _, text = auto_adjust_message(option, before=before, after=after, link=f"/borrower/{'x' * 64}/plans")
    assert message_issues(text) == []


def test_stage_messages_pass_message_policy():
    for stage, bal in ((1, 90_000), (1, None), (2, None)):
        _, text = stage_message(stage, due_on=date(2026, 12, 2), amount=117_000, balance=bal, link=plan_link("seller-x"))
        assert message_issues(text) == []
        assert "2026-12-02" in text


def test_stage_message_script_ids_and_balance():
    sid, text = stage_message(1, due_on=date(2026, 12, 2), amount=117_000, balance=90_000, link="x")
    assert sid == "balance_warning" and "(projected balance: $900.00)" in text and "$1,170.00" in text
    sid, text = stage_message(1, due_on=date(2026, 12, 2), amount=117_000, balance=None, link="x")
    assert sid == "balance_warning" and "projected balance" not in text and "$1,170.00" in text
    assert stage_message(2, due_on=date(2026, 12, 2), amount=1, balance=None, link="x")[0] == "self_plan_offer"
    with pytest.raises(ValueError):
        stage_message(3, due_on=date(2026, 12, 2), amount=1, balance=None, link="x")


def test_self_plan_offer_has_link_and_keep_option():
    _, text = stage_message(2, due_on=date(2026, 12, 2), amount=1, balance=None, link="/borrower/s/plans")
    assert "/borrower/s/plans" in text and "keep the current schedule" in text


def test_plan_link():
    assert plan_link("seller-x") == "/borrower/seller-x/plans"


def test_sim_now_is_10am_kst():
    assert sim_now(date(2026, 12, 1)).isoformat() == "2026-12-01T10:00:00+09:00"


def test_auto_contact_uses_simulated_10am_even_at_night():
    c = auto_contact("rp-1-s1", "balance_warning", "t", [], date(2026, 12, 1))
    assert c["status"] == "sent" and c["at"].startswith("2026-12-01T10:00") and c["by"] == "early_warning"
    assert (c["ref"], c["on"], c["script_id"], c["text"], c["reason"]) == ("rp-1-s1", "2026-12-01", "balance_warning", "t", None)


def test_auto_contact_respects_weekly_limit():
    full = [{"on": "2026-12-01", "status": "sent"}] * 7
    c = auto_contact("r", "balance_warning", "t", full, date(2026, 12, 1))
    assert (c["status"], c["reason"]) == ("deferred", "weekly_limit")
