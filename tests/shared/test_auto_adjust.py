import pytest

from shared.auto_adjust import auto_adjust_state, consent_record


@pytest.mark.parametrize("doc, state", [
    (None, "none"), ({}, "none"), ({"auto_adjust": None}, "none"),
    ({"auto_adjust": {"consented": True, "withdrawn_at": None}}, "on"),
    ({"auto_adjust": {"consented": True, "withdrawn_at": "2026-12-03T00:00:00+00:00"}}, "off"),
    ({"auto_adjust": {"consented": False}}, "none"),
])
def test_auto_adjust_state(doc, state):
    assert auto_adjust_state(doc) == state


def test_consent_record():
    assert consent_record("t") == {"consented": True, "terms_version": "aa-v1", "consented_at": "t", "withdrawn_at": None}
