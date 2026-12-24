import pytest

from opsmetrics.loan_pnl import BASE, loan_pnl, main, renewal_cost_ceiling


def test_base_case_matches_public_assumptions():
    r = loan_pnl(**BASE)
    assert [round(r[k]) for k in ("interest", "funding", "expected_loss", "contribution")] == [773, 244, 155, 375]


def test_zero_apr_has_no_interest():
    r = loan_pnl(6000, 0.0, 12, 0.0725, 0.046)
    assert r["interest"] == 0
    assert r["avg_balance"] == pytest.approx(3250)


def test_six_month_default_term_is_thinner():
    assert round(loan_pnl(**(BASE | {"months": 6}))["contribution"]) == 198


def test_fee_adds_to_contribution():
    gain = loan_pnl(**(BASE | {"fee_rate": 0.02}))["contribution"] - loan_pnl(**BASE)["contribution"]
    assert gain == pytest.approx(120)


def test_renewal_ceiling():
    assert renewal_cost_ceiling(1400, 375, 1) is None
    assert renewal_cost_ceiling(1400, 375, 4) == pytest.approx((1500 - 1400) / 3)
    assert renewal_cost_ceiling(3500, 375, 2) < 0


@pytest.mark.parametrize("bad", [{"principal": 0}, {"months": 0}, {"apr": -0.1}, {"loss_rate": -0.01}])
def test_rejects_invalid_inputs(bad):
    with pytest.raises(ValueError):
        loan_pnl(**(BASE | bad))


def test_cli_prints_tables(capsys):
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "$375" in out
    assert "| 기간" in out
    assert "재대출" in out
