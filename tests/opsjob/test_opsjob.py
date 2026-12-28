import json
from datetime import UTC, datetime, timedelta

import pytest

from journey.models import UsdStartRequest
from opsjob.run import (
    BUDGET_GUARD_USD, DEFAULT_AMOUNT_CENTS, Config, config_from_env, done, message, replayable, run,
)
from shared.contracts import USD_V1
from shared.portfolio import in_portfolio
from shared.segments import LOAD_GRID

T0 = datetime(2026, 11, 2, 1, 0, tzinfo=UTC)


class Clock:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t


class FakeQueue:
    def __init__(self):
        self.sent = []

    def send(self, body: str):
        self.sent.append(json.loads(body))


class FakeStore:
    """제출된 신청을 즉시(또는 지정 시점부터) awaiting_officer 상태 문서로 돌려준다."""

    def __init__(self, queue, tokens=0, stuck=(), model="gpt-5.4"):
        self.queue, self.tokens, self.stuck, self.model = queue, tokens, set(stuck), model

    def by_run(self, run_id):
        out = []
        for m in self.queue.sent:
            if m["run_id"] != run_id:
                continue
            reached = m["applicant_id"] not in self.stuck
            timeline = [{"status": "received", "at": m["submitted_at"]}]
            if reached:
                timeline.append({"status": "awaiting_officer", "at": m["submitted_at"]})
            usage = [{"model": self.model, "input_tokens": self.tokens, "output_tokens": 0, "calls": 1}]
            out.append({**USD_V1.model_dump(), "application_id": m["application_id"], "applicant_id": m["applicant_id"],
                        "status": "awaiting_officer" if reached else "underwritten", "run_id": run_id,
                        "submitted_at": m["submitted_at"], "timeline": timeline,
                        "business_name": "원문상호", "narrative": "에이전트서술",
                        "assessment": {"schema_version": "2", "review": {"passed": True},
                                       "recommendation": "approve", "summary": "판단서술"},
                        "steps": [{"step": "assess", "outcome": "ok", "agent": True, "usage": usage}]})
        return out


def cfg(tmp_path, **kw):
    base = dict(mode="load", run_id="load-1", count=4, interval_s=0, applicants=(), source="load",
                run_ids=(), wait_s=60, out_dir=tmp_path)
    return Config(**{**base, **kw})


def run_with(tmp_path, store_kw=None, **kw):
    q, clock = FakeQueue(), Clock()
    store = FakeStore(q, **(store_kw or {}))
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        clock.t += timedelta(seconds=s)

    summary = run(cfg(tmp_path, **kw), queue=q, store=store, clock=clock, sleep=sleep,
                  prices={"gpt-5.4": {"input_per_1m": 1.0, "output_per_1m": 1.0}})
    return summary, q, sleeps


def test_message_shape():
    m = message("load-1", 3, "load-healthy-01", T0, "load")
    assert m == {**USD_V1.model_dump(), "application_id": "load-1-03", "applicant_id": "load-healthy-01",
                 "requested_amount_cents": LOAD_GRID[0].requested_amount_cents,
                 "requested_tenor_months": 6, "submitted_at": T0.isoformat(), "source": "load", "run_id": "load-1"}


def test_message_amount_follows_load_grid_and_defaults_otherwise():
    amounts = {message("r", 1, a.applicant_id, T0, "load")["requested_amount_cents"] for a in LOAD_GRID}
    assert amounts == {a.requested_amount_cents for a in LOAD_GRID} and len(amounts) > 1
    assert message("r", 1, "seller-dailylook-01", T0, "fault")["requested_amount_cents"] == DEFAULT_AMOUNT_CENTS


@pytest.mark.parametrize("applicant_id", [a.applicant_id for a in LOAD_GRID] + ["seller-dailylook-01"])
def test_message_is_usd_start_request_in_portfolio(applicant_id):
    """오케스트레이터 진입 검증을 통과하고, 문서 태그가 by_run의 USD 포트폴리오 조건에 맞는다."""
    m = message("load-20261102010000", 48, applicant_id, T0, "load")
    start = UsdStartRequest.model_validate_json(json.dumps(m))
    assert in_portfolio(m) and isinstance(m["requested_amount_cents"], int)
    assert start.requested_amount_cents == m["requested_amount_cents"]


def test_application_id_matches_entry_pattern():
    import re
    assert re.match(r"^[a-z0-9][a-z0-9-]{2,62}$", message("load-20261102010000", 24, "x", T0, "load")["application_id"])


def test_load_submits_grid_in_order_and_writes_outputs(tmp_path):
    summary, q, _ = run_with(tmp_path)
    assert [m["applicant_id"] for m in q.sent] == ["load-healthy-01", "load-mismatch-01", "load-stress-01", "load-thin-01"]
    assert summary["submitted"] == 4 and summary["reached"] == 4 and summary["unreached"] == []
    docs = json.loads((tmp_path / "docs.json").read_text(encoding="utf-8"))
    assert len(docs["runs"]["load-1"]) == 4
    assert json.loads((tmp_path / "summary.json").read_text(encoding="utf-8")) == summary


def test_wait_reports_unreached(tmp_path):
    summary, _, _ = run_with(tmp_path, store_kw={"stuck": {"load-thin-01"}}, wait_s=120)
    assert summary["reached"] == 3
    assert summary["unreached"] == [{"application_id": "load-1-04", "status": "underwritten"}]


def test_budget_guard_stops_submission(tmp_path):
    # 건당 1M 입력 토큰 × $1 = $1/건 → 24건 예상 $24 > $8
    summary, q, _ = run_with(tmp_path, store_kw={"tokens": 1_000_000}, count=24)
    assert len(q.sent) == 3 and summary["aborted"] is True
    assert summary["guard"]["projected_usd"] == pytest.approx(24.0)
    assert summary["guard"]["limit_usd"] == BUDGET_GUARD_USD


def test_raised_budget_lets_same_load_finish(tmp_path):
    summary, q, _ = run_with(tmp_path, store_kw={"tokens": 1_000_000}, count=24, budget_usd=25.0)
    assert len(q.sent) == 24 and summary["aborted"] is False
    assert summary["guard"]["limit_usd"] == 25.0 and summary["guard"]["reason"] is None


@pytest.mark.parametrize(("value", "ok"), [(None, BUDGET_GUARD_USD), ("20", 20.0), ("0", None), ("31", None)])
def test_budget_from_env_is_bounded(tmp_path, value, ok):
    env = {"OPS_MODE": "load", "OPS_RUN_ID": "load-1", **({"OPS_BUDGET_USD": value} if value else {})}
    if ok is None:
        with pytest.raises(ValueError, match="OPS_BUDGET_USD"):
            config_from_env(env, tmp_path)
    else:
        assert config_from_env(env, tmp_path).budget_usd == ok


def test_submit_mode_uses_given_applicants(tmp_path):
    summary, q, _ = run_with(tmp_path, mode="submit", run_id="fault-1", source="fault",
                             applicants=("seller-dailylook-01", "seller-glowlab-03"))
    assert [m["applicant_id"] for m in q.sent] == ["seller-dailylook-01", "seller-glowlab-03"]
    assert {m["source"] for m in q.sent} == {"fault"}


def test_collect_mode_submits_nothing(tmp_path):
    summary, q, _ = run_with(tmp_path, mode="collect", run_ids=("load-1",))
    assert q.sent == [] and summary["mode"] == "collect"
    assert json.loads((tmp_path / "docs.json").read_text(encoding="utf-8")) == {"runs": {"load-1": []}}


def test_done_rule():
    assert done({"status": "failed", "timeline": []})
    assert done({"status": "assessed", "timeline": [{"status": "awaiting_officer"}]})
    assert not done({"status": "underwritten", "timeline": [{"status": "received"}]})


def test_config_from_env_validates():
    from opsjob.run import config_from_env

    with pytest.raises(ValueError):
        config_from_env({"OPS_MODE": "load", "OPS_RUN_ID": "bad id"})
    with pytest.raises(ValueError):
        config_from_env({"OPS_MODE": "load", "OPS_RUN_ID": "ok", "OPS_COUNT": "49"})
    c = config_from_env({"OPS_MODE": "submit", "OPS_RUN_ID": "f-1", "OPS_APPLICANTS": "a,b", "OPS_SOURCE": "fault"})
    assert c.applicants == ("a", "b") and c.count == 48
    # 최악 2·대기 + 47·15초 = 3705초 < job-ops replicaTimeout 5400초
    assert c.wait_s == 1500 and c.interval_s == 15

@pytest.mark.parametrize("run_id", ["load_1", "v1.2", "-x", "a" * 61])
def test_config_rejects_run_id_that_breaks_application_id(run_id):
    from opsjob.run import config_from_env

    with pytest.raises(ValueError):
        config_from_env({"OPS_MODE": "load", "OPS_RUN_ID": run_id})


def test_config_accepts_longest_valid_run_id():
    from opsjob.run import config_from_env

    assert config_from_env({"OPS_MODE": "load", "OPS_RUN_ID": "A" * 60}).run_id == "A" * 60


@pytest.mark.parametrize("env", [
    {"OPS_MODE": "load", "OPS_RUN_ID": "load-1", "OPS_SOURCE": "console"},
    {"OPS_MODE": "submit", "OPS_RUN_ID": "f-1", "OPS_SOURCE": ""},
    {"OPS_MODE": "submit", "OPS_RUN_ID": "f-1", "OPS_SOURCE": "fault"},
    {"OPS_MODE": "collect", "OPS_RUN_ID": "c-1"},
])
def test_config_rejects_bad_source_or_missing_mode_inputs(env):
    from opsjob.run import config_from_env

    with pytest.raises(ValueError):
        config_from_env(env)


def test_guard_records_unpriced_calls_without_aborting(tmp_path):
    summary, q, _ = run_with(tmp_path, store_kw={"model": "mystery"}, count=4)
    assert len(q.sent) == 4 and summary["aborted"] is False
    assert summary["guard"]["unpriced_calls"] == 3


def test_guard_aborts_when_sample_has_no_finished_docs(tmp_path):
    # 표본이 하나도 끝나지 않으면 비용을 추정할 수 없다(0달러로 보고 계속 보내지 않는다).
    stuck = {a.applicant_id for a in LOAD_GRID[:3]}
    summary, q, _ = run_with(tmp_path, store_kw={"stuck": stuck}, count=24, wait_s=60)
    assert len(q.sent) == 3 and summary["aborted"] is True
    guard = summary["guard"]
    assert guard["reason"] == "inconclusive"
    assert guard["per_application_usd"] is None and guard["projected_usd"] is None
    assert guard["sample"] == 0


def test_guard_reason_when_over_budget(tmp_path):
    summary, _, _ = run_with(tmp_path, store_kw={"tokens": 1_000_000}, count=24)
    assert summary["guard"]["reason"] == "over_budget"


def test_docs_keep_only_projected_fields(tmp_path):
    run_with(tmp_path)
    text = (tmp_path / "docs.json").read_text(encoding="utf-8")
    assert "원문상호" not in text and "에이전트서술" not in text and "판단서술" not in text
    doc = json.loads(text)["runs"]["load-1"][0]
    assert "business_name" not in doc and doc["assessment"] == {"schema_version": "2", "review": {"passed": True}, "recommendation": "approve"}


def test_collect_mode_projects_stored_docs(tmp_path):
    q = FakeQueue()
    q.sent = [message("load-1", i, a, T0, "load") for i, a in enumerate(["load-healthy-01", "load-thin-01"], 1)]
    summary = run(cfg(tmp_path, mode="collect", run_id="c-1", run_ids=("load-1", "load-2")), queue=FakeQueue(),
                  store=FakeStore(q), prices={})
    assert summary["runs"] == {"load-1": 2, "load-2": 0}
    runs = json.loads((tmp_path / "docs.json").read_text(encoding="utf-8"))["runs"]
    assert [d["application_id"] for d in runs["load-1"]] == ["load-1-01", "load-1-02"] and runs["load-2"] == []
    assert "business_name" not in runs["load-1"][0]


def test_opsjob_sends_start_to_journey():
    from journey.driver import event_from_message
    from opsjob.azure import QueueSender

    class Bus:
        def __init__(self):
            self.sent = []

        def send(self, envelope):
            self.sent.append(envelope)

    bus = Bus()
    m = message("load-1", 3, "load-healthy-01", T0, "load")
    QueueSender(bus).send(json.dumps(m))
    [env] = bus.sent
    assert (env.queue, env.message_id, env.session_id, env.body) == ("journey", "start:load-1-03", "load-1-03", m)
    application_id, event = event_from_message(env.body, env.session_id)
    assert (application_id, event.kind) == ("load-1-03", "start")


def loan(i, status=None, **mon):
    doc = {**USD_V1.model_dump(), "id": f"ln-mix-{i}", "amount_cents": 500_000}
    if status:
        doc["monitoring"] = {"status": status, "processed_week": 26, **mon}
    return doc


class ReplayStore(FakeStore):
    def __init__(self, queue, loans=(), **kw):
        super().__init__(queue, **kw)
        self.all_loans = {d["id"]: d for d in loans}
        self.replayable_calls = []

    def replayable_loans(self, limit):
        self.replayable_calls.append(limit)
        return list(self.all_loans.values())[:limit]

    def loans(self, ids):
        return [self.all_loans[i] for i in ids if i in self.all_loans]


class FakeReplays:
    """재생을 보낼 때 신청이 몇 건 나가 있었는지 함께 남긴다."""

    def __init__(self, queue):
        self.queue, self.sent = queue, []

    def send(self, doc):
        self.sent.append((len(self.queue.sent), doc["id"]))


def run_mixed(tmp_path, loans, store_kw=None, **kw):
    q = FakeQueue()
    store, replays = ReplayStore(q, loans, **(store_kw or {})), FakeReplays(q)
    summary = run(cfg(tmp_path, **kw), queue=q, store=store, replay_queue=replays, clock=Clock(), sleep=lambda s: None,
                  prices={"gpt-5.4": {"input_per_1m": 1.0, "output_per_1m": 1.0}})
    return summary, q, store, replays


def test_load_sends_replays_after_guard_sample(tmp_path):
    loans = [loan(1), loan(2, "completed"), loan(3, "failed")]
    summary, q, _, replays = run_mixed(tmp_path, loans, count=8, replays=3)
    assert replays.sent == [(3, "ln-mix-1"), (3, "ln-mix-2"), (3, "ln-mix-3")]
    assert len(q.sent) == 8
    mixed = summary["replays"]
    assert mixed["requested"] == 3 and mixed["sent"] == ["ln-mix-1", "ln-mix-2", "ln-mix-3"]
    assert mixed["status"]["ln-mix-2"] == {"status": "completed", "processed_week": 26}
    assert mixed["status"]["ln-mix-1"] == {"status": None, "processed_week": None}


def test_load_sends_only_available_replays_and_records_shortfall(tmp_path):
    summary, _, store, replays = run_mixed(tmp_path, [loan(1)], count=8, replays=3)
    assert store.replayable_calls == [3] and [i for _, i in replays.sent] == ["ln-mix-1"]
    assert summary["replays"]["requested"] == 3 and summary["replays"]["sent"] == ["ln-mix-1"]


def test_load_without_replays_sends_none(tmp_path):
    summary, _, store, replays = run_mixed(tmp_path, [loan(1)], count=8)
    assert store.replayable_calls == [] and replays.sent == [] and "replays" not in summary


def test_aborted_load_sends_no_replays(tmp_path):
    summary, _, _, replays = run_mixed(tmp_path, [loan(1)], store_kw={"tokens": 1_000_000}, count=24, replays=1)
    assert summary["aborted"] is True and replays.sent == []
    assert summary["replays"] == {"requested": 1, "sent": [], "status": {}}


def test_small_load_sends_replays_after_all_applications(tmp_path):
    # 표본 가드가 돌지 않는 작은 부하(3건 이하)는 신청을 다 보낸 뒤에 재생을 섞는다.
    _, _, _, replays = run_mixed(tmp_path, [loan(1)], count=2, replays=1)
    assert replays.sent == [(2, "ln-mix-1")]


@pytest.mark.parametrize(("doc", "ok"), [
    (loan(1), True),
    (loan(2, "completed"), True),
    (loan(3, "stopped"), True),
    (loan(4, "failed"), True),
    # 동의 원장이 없거나 동의가 끝난 대출은 다시 보내도 시작 단계에서 같은 이유로 끝난다.
    (loan(10, "failed", error="consent_reissue_unavailable"), False),
    (loan(11, "stopped", error="monitoring_consent_ended"), False),
    (loan(12, "failed", error="RuntimeError"), True),
    (loan(5, "replaying"), False),
    (loan(6, "awaiting_resume"), False),
    (loan(7, "completed", payoff_pending="consents"), False),
    ({**loan(8), "repaid_at": "2026-12-01T00:00:00+00:00"}, False),
    ({**loan(9), "currency": "KRW"}, False),
])
def test_replayable_rule(doc, ok):
    assert replayable(doc) is ok


def test_replayable_query_prefers_recent_loans_and_skips_dead_consents():
    from opsjob.azure import REPLAYABLE_QUERY

    # 오래된 대출일수록 동의 원장이 없을 가능성이 커서 최근 승인 대출부터 고르고, 영구 실패는 쿼리에서 미리 뺀다.
    assert REPLAYABLE_QUERY.endswith(" ORDER BY c.approved_at DESC")
    assert "'consent_reissue_unavailable'" in REPLAYABLE_QUERY and "'monitoring_consent_ended'" in REPLAYABLE_QUERY


def test_cosmos_replayable_loans_require_granted_underwriting_consent():
    from opsjob.azure import CosmosRuns

    class NotFound(Exception):
        status_code = 404

    class Loans:
        def query_items(self, query, **kw):
            yield from docs

    class Consents:
        def __init__(self):
            self.reads = []

        def read_item(self, item, partition_key):
            self.reads.append(item)
            if item not in status:
                raise NotFound()
            return {"id": item, "status": status[item]}

    # smoke는 끝에 동의를 만료시키고, 시작 단계의 동의 종료는 대출 문서에 흔적을 남기지 않는다.
    docs = [{**loan(i), "underwriting_consent_id": f"c-{i}"} for i in (1, 2, 3, 4, 5)]
    status = {"c-1": "expired", "c-3": "granted", "c-4": "granted", "c-5": "granted"}
    job = CosmosRuns.__new__(CosmosRuns)
    job._loans, job._consents = Loans(), Consents()
    assert [d["id"] for d in job.replayable_loans(2)] == ["ln-mix-3", "ln-mix-4"]
    assert job._consents.reads == ["c-1", "c-2", "c-3", "c-4"]


@pytest.mark.parametrize(("env", "ok"), [
    ({}, 0), ({"OPS_REPLAYS": "20"}, 20), ({"OPS_REPLAYS": "21"}, None), ({"OPS_REPLAYS": "-1"}, None),
    ({"OPS_MODE": "submit", "OPS_APPLICANTS": "a", "OPS_REPLAYS": "1"}, None),
])
def test_config_rejects_replays_out_of_range(tmp_path, env, ok):
    base = {"OPS_MODE": "load", "OPS_RUN_ID": "load-1"}
    if ok is None:
        with pytest.raises(ValueError, match="OPS_REPLAYS"):
            config_from_env({**base, **env}, tmp_path)
    else:
        assert config_from_env({**base, **env}, tmp_path).replays == ok


def test_run_requires_replay_queue_when_replays_requested(tmp_path):
    q = FakeQueue()
    with pytest.raises(ValueError, match="replay_queue"):
        run(cfg(tmp_path, replays=1), queue=q, store=ReplayStore(q), prices={})


def test_replay_sender_matches_console_replay_command():
    from journey.models import ReplayRequest
    from opsjob.azure import ReplaySender
    from shared.contracts import UsdProduct

    class Bus:
        def __init__(self):
            self.sent = []

        def send(self, envelope):
            self.sent.append(envelope)

    bus = Bus()
    ReplaySender(bus, "load-1").send(loan(1, "completed"))
    [env] = bus.sent
    assert (env.queue, env.message_id, env.session_id) == ("monitoring-replay", "replay:load-1:ln-mix-1", None)
    assert env.body == {"loan_id": "ln-mix-1", **USD_V1.model_dump()}
    command = {k: v for k, v in env.body.items() if k not in UsdProduct.model_fields}
    assert ReplayRequest.model_validate(command).action == "start"
