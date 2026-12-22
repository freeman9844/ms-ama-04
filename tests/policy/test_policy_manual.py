import hashlib

import pytest

from policy.manual import ManualError, manual_blob_name, manual_published, parse_manual, read_manual, rule_codes
from policy.rules import bundled_versions, load_rules


def _manual(code, purpose="A.", title="T"):
    return (f"## {code} \u2014 {title}\n### Purpose\n{purpose}\n"
            "### What to verify\nB.\n### Common false signals\nC.\n").encode()


@pytest.mark.parametrize("version", bundled_versions())
def test_manual_sections_match_ruleset_codes(version):
    passages = parse_manual(version, read_manual(version))
    assert {p.code for p in passages} == set(rule_codes(load_rules(version)))
    assert len(passages) == 3 * len(rule_codes(load_rules(version)))


@pytest.mark.parametrize("version", bundled_versions())
def test_manual_hash_and_revision_are_published(version):
    entry = manual_published()[version]
    assert entry["revision"] >= 1
    assert hashlib.sha256(read_manual(version)).hexdigest() == entry["sha256"]
    assert b"\r\n" not in read_manual(version)


def test_parse_rejects_digits_outside_codes():
    parse_manual("usd-v1", _manual("R001", purpose="Wait six months, unlike S001."))
    with pytest.raises(ManualError):
        parse_manual("usd-v1", _manual("R001", purpose="Wait 6 months."))
    with pytest.raises(ManualError):
        parse_manual("usd-v1", _manual("R001", title="Under 6 months"))


def test_parse_rejects_missing_or_reordered_sections():
    with pytest.raises(ManualError):
        parse_manual("usd-v1", b"## R001 \xe2\x80\x94 T\n### Purpose\nA.\n### Common false signals\nB.\n")
    with pytest.raises(ManualError):
        parse_manual("usd-v1", b"## R001 \xe2\x80\x94 T\n### What to verify\nA.\n### Purpose\nB.\n"
                               b"### Common false signals\nC.\n")


@pytest.mark.parametrize("raw", [
    _manual("R001") + _manual("R001"),
    _manual("X001"),
    _manual("R001", purpose="  "),
    b"## R001 - T\n" + _manual("R001").split(b"\n", 1)[1],
    b"## R001 \xe2\x80\x94 T\nStray text.\n" + _manual("R001").split(b"\n", 1)[1],
    _manual("R001") + b"##R002 \xe2\x80\x94 x\n",
    _manual("R001") + b"#### Note\n",
    _manual("R001") + b"# Stray\n",
    _manual("R001") + b"\xff\n",
], ids=["duplicate", "bad-code", "empty-body", "no-em-dash", "text-before-subsection",
        "h2-without-space", "h4", "stray-h1", "invalid-utf8"])
def test_parse_rejects_malformed_sections(raw):
    with pytest.raises(ManualError):
        parse_manual("usd-v1", raw)


def test_passage_id_and_path():
    p = parse_manual("usd-v2", b"# Manual\n\nPreamble.\n\n" + _manual("R108"))[1]
    assert (p.id, p.path, p.section, p.heading) == ("usd-v2-R108-verify", "manual.R108.verify", "verify",
                                                    "What to verify")
    assert (p.title, p.content) == ("T", "B.")


def test_blob_name():
    assert manual_blob_name("usd-v2", 1) == "manual-usd-v2-r1.md"
