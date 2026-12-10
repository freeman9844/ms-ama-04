import json
import re
import threading
from datetime import date

import pytest

from agents.classify import Category, classify
from agents.runtime import AgentError, AgentRun
from agents.txn_classify import (
    ABSTAIN,
    CRITERIA,
    DECISION_INSTRUCTIONS,
    FALLBACK_INSTRUCTIONS,
    FALLBACK_SCHEMA,
    LABELS,
    PIPELINE_VERSION,
    DecisionError,
    FallbackOutput,
    LlmFallback,
    _key,
    classify_unresolved,
    normalize,
)
from mockapis.demo import build_usd_cases
from shared.contracts import USD_V1, UsdTransaction
from shared.pseudonymize import Pseudonymizer, find_pii

AS_OF = date(2026, 11, 2)
KEY = b"c" * 32


@pytest.fixture(scope="module")
def seller():
    return build_usd_cases(AS_OF)["seller-dailylook-01"]


def txn(i, description, amount=-30_000, code="TRANSFER_OUT"):
    return UsdTransaction(
        **USD_V1.model_dump(),
        txn_id=f"t-{i:03d}",
        booked_on=date(2026, 9, 1 + i % 28),
        amount_cents=amount,
        balance_after_cents=1_000_000,
        description=description,
        txn_type_code=code,
    )


class FakeDecider:
    def __init__(self, answers=None, default=("supplier", 0.95), errors=()):
        self.answers, self.default, self.errors = answers or {}, default, set(errors)
        self.states: list[dict] = []
        self._lock = threading.Lock()

    def choose(self, state):
        with self._lock:
            self.states.append(state)
        if state["description"] in self.errors:
            raise DecisionError("HTTP 429")
        return self.answers.get(state["description"], self.default)


class FakeFallback:
    def __init__(self, labels=None, error=None):
        self.labels, self.error = labels or {}, error
        self.calls: list[list[dict]] = []

    def classify(self, items):
        self.calls.append(items)
        if self.error:
            raise self.error
        return {i["key"]: self.labels.get(i["description"], ABSTAIN) for i in items}


class MemoryCache:
    def __init__(self, entries=None, fail=False):
        self.entries, self.fail = dict(entries or {}), fail
        self.gets: list[str] = []

    def get(self, key):
        self.gets.append(key)
        if self.fail:
            raise RuntimeError("cosmos down")
        return self.entries.get(key)

    def put(self, key, entry):
        if self.fail:
            raise RuntimeError("cosmos down")
        self.entries[key] = entry


def run(txns, decider, **kw):
    kw.setdefault("industry", "Apparel")
    kw.setdefault("mask", lambda s: s)
    return classify_unresolved(txns, decider=decider, **kw)


def test_criteria_have_explicit_abstain_choice():
    assert ABSTAIN == "cannot_tell" and ABSTAIN in CRITERIA and ABSTAIN not in LABELS
    assert {"supplier", "loan_repayment", "high_cost_lender", "owner_transfer"} <= set(LABELS)


def test_criteria_are_english_for_us_sellers():
    texts = [*CRITERIA.values(), DECISION_INSTRUCTIONS, FALLBACK_INSTRUCTIONS]
    assert not any(re.search("[가-힣]", s) for s in texts)
    assert "marketplace seller" in DECISION_INSTRUCTIONS and "cannot_tell" in DECISION_INSTRUCTIONS


def test_pipeline_version_is_usd():
    assert PIPELINE_VERSION == "semantic-usd-v1"
    assert _key("Apparel", "outflow", "AUTO_DEBIT", "x") == _key("Apparel", "outflow", "AUTO_DEBIT", "x")
    import hashlib

    legacy = hashlib.sha256(b"semantic-v2|Apparel|outflow|AUTO_DEBIT|x").hexdigest()[:32]
    assert _key("Apparel", "outflow", "AUTO_DEBIT", "x") != legacy


def test_normalize_collapses_width_space_and_numbers():
    assert normalize("  Acme　Fabric  1102 ") == "Acme Fabric"
    assert normalize("ＡＢＣ Capital  repayment") == "ABC Capital repayment"
    assert normalize("P2P repayment") == "P2P repayment"


def test_only_unique_unclassified_descriptions_reach_decision_model(seller):
    decider = FakeDecider()
    result = run(seller.transactions, decider)
    sent = sorted(s["description"] for s in decider.states)
    assert sent == ["Dongdaemun Fabric inventory"]
    assert {s["business_industry"] for s in decider.states} == {"Apparel"}
    assert {(s["direction"], s["transaction_type"]) for s in decider.states} == {("outflow", "TRANSFER_OUT")}
    supplier_txns = [t for t in seller.transactions if t.description in sent]
    m = result.metrics
    assert (m["unclassified_txns"], m["unique_descriptions"], m["decision_calls"]) == (len(supplier_txns), 1, 1)
    assert result.overrides == {}  # 공급처는 이미 영업비용이라 특성에 반영할 것이 없다
    assert {i["label"] for i in result.items} == {"supplier"}
    assert sum(i["count"] for i in result.items) == len(supplier_txns)
    assert result.labels == {t.txn_id: "supplier" for t in supplier_txns}


def test_debt_labels_override_outflows_only():
    txns = [txn(1, "Hanbit Capital"), txn(2, "Hanbit Capital"),
            txn(3, "Hanbit Capital", amount=50_000, code="TRANSFER_IN")]
    result = run(txns, FakeDecider(default=("high_cost_lender", 0.93)))
    assert result.overrides == {"t-001": Category.HIGH_COST_LENDER, "t-002": Category.HIGH_COST_LENDER}
    assert result.metrics["override_txns"] == 2
    assert result.labels == {"t-001": "high_cost_lender", "t-002": "high_cost_lender"}  # 입금은 지출 라벨이 없다


def test_owner_transfer_by_model_is_signal_only():
    result = run([txn(1, "PER wire"), txn(2, "PER wire")], FakeDecider(default=("owner_transfer", 0.9)))
    assert result.overrides == {}
    assert result.metrics["owner_transfer_txns"] == 2


def test_abstain_low_confidence_and_errors_go_to_one_fallback_call():
    decider = FakeDecider(
        answers={"Mangwon Produce": (ABSTAIN, 0.63), "Busan Seafood Inc": ("supplier", 0.66)}, errors={"XK-2231"}
    )
    fallback = FakeFallback(labels={"Mangwon Produce": "supplier", "Busan Seafood Inc": "supplier"})
    txns = [txn(1, "Mangwon Produce"), txn(2, "Busan Seafood Inc"), txn(3, "XK-2231"), txn(4, "Haedong Liquor")]
    result = run(txns, decider, fallback=fallback, threshold=0.7)
    assert len(fallback.calls) == 1
    assert sorted(i["description"] for i in fallback.calls[0]) == ["Busan Seafood Inc", "Mangwon Produce", "XK-2231"]
    by_desc = {i["description"]: i for i in result.items}
    assert by_desc["Haedong Liquor"]["source"] == "decision" and by_desc["Haedong Liquor"]["confidence"] == 0.95
    assert by_desc["Mangwon Produce"]["source"] == "fallback" and by_desc["Mangwon Produce"]["label"] == "supplier"
    assert by_desc["XK-2231"]["source"] == "none" and by_desc["XK-2231"]["label"] is None
    m = result.metrics
    assert (m["abstained"], m["low_confidence"], m["decision_errors"]) == (1, 1, 1)
    assert (m["fallback_items"], m["fallback_resolved"], m["unresolved"]) == (3, 2, 1)


def test_decision_errors_go_to_fallback_and_never_raise():
    decider = FakeDecider(errors={"Leadcorp installment"})
    ok = run([txn(1, "Leadcorp installment", code="AUTO_DEBIT")], decider,
             fallback=FakeFallback(labels={"Leadcorp installment": "high_cost_lender"}))
    assert ok.metrics["decision_errors"] == 1 and ok.metrics["fallback_resolved"] == 1
    assert ok.overrides == {"t-001": Category.HIGH_COST_LENDER}
    failed = run([txn(1, "Leadcorp installment", code="AUTO_DEBIT")], decider,
                 fallback=FakeFallback(error=AgentError("down", None)))
    assert failed.metrics["fallback_errors"] == 1 and failed.metrics["unresolved"] == 1
    assert failed.overrides == {}


def test_without_fallback_uncertain_items_stay_unresolved():
    result = run([txn(1, "Mangwon Produce")], FakeDecider(default=(ABSTAIN, 0.7)))
    assert result.items[0]["label"] is None and result.metrics["unresolved"] == 1


def test_fallback_failure_never_raises():
    result = run([txn(1, "Mangwon Produce")], FakeDecider(default=(ABSTAIN, 0.7)),
                 fallback=FakeFallback(error=RuntimeError()))
    assert result.items[0]["source"] == "none" and result.metrics["fallback_errors"] == 1


def test_cache_hit_skips_model_and_new_results_are_cached():
    cache = MemoryCache()
    first = run([txn(1, "Haedong Liquor", code="AUTO_DEBIT")], FakeDecider(), cache=cache)
    key = first.items[0]["key"]
    assert cache.entries[key]["label"] == "supplier" and cache.entries[key]["description"] == "Haedong Liquor"
    assert cache.entries[key]["pipeline"] == "semantic-usd-v1"

    decider = FakeDecider()
    second = run([txn(2, "Haedong Liquor  ", code="AUTO_DEBIT")], decider, cache=cache)
    assert decider.states == [] and second.metrics["cache_hits"] == 1
    assert second.items[0]["source"] == "cache" and second.items[0]["key"] == key


def test_cache_key_depends_on_industry():
    a = run([txn(1, "Haedong Liquor")], FakeDecider(), industry="Food").items[0]["key"]
    b = run([txn(1, "Haedong Liquor")], FakeDecider(), industry="Apparel").items[0]["key"]
    assert a != b


def test_pseudonymized_descriptions_are_masked_and_never_cached():
    p = Pseudonymizer(KEY, {"Minsu Kim": "PERSON"})
    cache = MemoryCache()
    decider = FakeDecider(default=("owner_transfer", 0.9))
    result = run([txn(1, "Minsu Kim wire", code="AUTO_DEBIT")], decider, cache=cache, mask=p.mask)
    (state,) = decider.states
    assert "Minsu Kim" not in json.dumps(state)
    assert find_pii(result.items[0]["description"], {"Minsu Kim": "PERSON"}) == []
    assert cache.gets == [] and cache.entries == {}


def test_transfer_narratives_are_never_cached():
    # 이체 적요에는 사전에 없는 제3자 이름이 들어갈 수 있다(예: "Jane Lee living costs"). 공유 캐시에 남기지 않는다.
    cache = MemoryCache()
    decider = FakeDecider()
    txns = [txn(1, "Jane Lee living costs"), txn(2, "Tom Park support", amount=20_000, code="TRANSFER_IN")]
    result = run(txns, decider, cache=cache)
    assert len(decider.states) == 2 and {i["source"] for i in result.items} == {"decision"}
    assert cache.gets == [] and cache.entries == {}


def test_cache_failure_degrades_to_model_calls():
    result = run([txn(1, "Haedong Liquor", code="AUTO_DEBIT")], FakeDecider(), cache=MemoryCache(fail=True))
    assert result.items[0]["source"] == "decision" and result.metrics["cache_errors"] == 2


def test_rule_classified_transactions_are_untouched(seller):
    decider = FakeDecider()
    run([t for t in seller.transactions if classify(t) is not Category.UNCLASSIFIED_OUT], decider)
    assert decider.states == []


# --- Luna LLM 대체 분류 ---

class ScriptedRunner:
    def __init__(self, output):
        self.output, self.calls = output, []

    def run(self, spec, input_text, handlers):
        self.calls.append((spec, input_text, handlers))
        return AgentRun(spec.name, "1", "conv_f", FallbackOutput.model_validate(self.output), [], 10, 0)


def test_llm_fallback_returns_known_keys_only():
    runner = ScriptedRunner({"items": [{"key": "k1", "label": "supplier"}, {"key": "zz", "label": "rent"}]})
    labels = LlmFallback(runner, "gpt-5.6-luna").classify(
        [{"key": "k1", "description": "Mangwon Produce", "direction": "outflow", "transaction_type": "TRANSFER_OUT",
          "business_industry": "Food"}]
    )
    assert labels == {"k1": "supplier"}
    spec, text, handlers = runner.calls[0]
    assert spec.name == "txn-classifier" and spec.model == "gpt-5.6-luna"
    assert spec.tools == () and handlers == {}
    assert "Mangwon Produce" in text and spec.output_schema == FALLBACK_SCHEMA
    assert FALLBACK_SCHEMA["properties"]["items"]["items"]["properties"]["label"]["enum"] == [*LABELS, ABSTAIN]


class RegisteringRunner:
    def __init__(self, output=None):
        self.output, self.kwargs, self.responses = output or {"items": []}, None, 0

    def run(self, spec, input_text, handlers, **kwargs):
        self.kwargs = kwargs
        if kwargs.get("register") is not None:
            kwargs["register"]("conv_r", [])
        self.responses += 1
        return AgentRun(spec.name, "1", "conv_r", FallbackOutput.model_validate(self.output), [], 10, 0)


def test_llm_fallback_forwards_register_only_when_given():
    seen = []
    runner = RegisteringRunner()
    LlmFallback(runner, "gpt-5.6-luna", register=lambda c, ids: seen.append((c, ids))).classify(
        [{"key": "k1", "description": "x"}]
    )
    assert seen == [("conv_r", [])] and callable(runner.kwargs["register"])
    LlmFallback(runner, "gpt-5.6-luna").classify([{"key": "k1", "description": "x"}])
    assert runner.kwargs == {}


def test_register_refusal_stops_classification_instead_of_counting_as_fallback_error():
    class Ended(RuntimeError):
        pass

    def refuse(conversation_id, container_ids):
        raise Ended("consent ended")

    runner = RegisteringRunner()
    fallback = LlmFallback(runner, "gpt-5.6-luna", register=refuse)
    with pytest.raises(Ended):
        run([txn(1, "Haedong Liquor")], FakeDecider(default=("cannot_tell", 0.2)), fallback=fallback)
    assert runner.responses == 0

    class Down:
        def run(self, spec, input_text, handlers, *, register=None):
            raise AgentError("model down", "conv_e")

    other = LlmFallback(Down(), "gpt-5.6-luna", register=refuse)
    result = run([txn(1, "Haedong Liquor")], FakeDecider(default=("cannot_tell", 0.2)), fallback=other)
    assert result.metrics["fallback_errors"] == 1


def test_register_refusal_surfaces_even_when_runner_wraps_the_exception():
    class Ended(RuntimeError):
        pass

    def refuse(conversation_id, container_ids):
        raise Ended("consent ended")

    class WrappingRunner:
        def run(self, spec, input_text, handlers, *, register=None):
            try:
                register("conv_w", [])
            except Exception as e:
                raise AgentError("wrapped", "conv_w") from e

    fallback = LlmFallback(WrappingRunner(), "gpt-5.6-luna", register=refuse)
    with pytest.raises(Ended):
        run([txn(1, "Haedong Liquor")], FakeDecider(default=("cannot_tell", 0.2)), fallback=fallback)


class FailingFallbackRunner:
    def run(self, spec, input_text, handlers):
        raise AgentError("model down", "conv_e")


def test_llm_fallback_keeps_conversation_ids_for_deletion():
    ok = LlmFallback(ScriptedRunner({"items": []}), "gpt-5.6-luna")
    ok.classify([{"key": "k1", "description": "x"}])
    assert ok.conversations == ["conv_f"]
    failing = LlmFallback(FailingFallbackRunner(), "gpt-5.6-luna")
    with pytest.raises(AgentError):
        failing.classify([{"key": "k1", "description": "x"}])
    assert failing.conversations == ["conv_e"]
