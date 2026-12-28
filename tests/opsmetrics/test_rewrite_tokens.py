import json
from pathlib import Path

import pytest

from opsmetrics.rewrite_tokens import TokenSplit, load_run, split_analyst_tokens

ROOT = Path(__file__).resolve().parents[2]


def _u(model, i, o):
    return {"model": model, "input_tokens": i, "output_tokens": o, "calls": 1}


def test_split_separates_draft_rewrite_retry_and_ignores_reviewer():
    docs = [
        {"steps": [{"step": "assess", "usage": [_u("gpt-5.6-luna", 999, 1), _u("gpt-5.6-sol", 10, 5),
                                                _u("gpt-5.6-luna", 999, 1), _u("gpt-5.6-sol", 7, 3)]},
                   {"step": "assess", "usage": [_u("gpt-5.6-sol", 4, 1)]}]},
        {"steps": [{"step": "collect", "usage": None}]},
        {"steps": [{"step": "assess", "usage": None}]},
    ]
    s = split_analyst_tokens(docs)
    assert s == TokenSplit(applications=3, draft=15, rewrite=10, retry=5, multi_round=1, retried=1)
    assert s.per_application() == {"draft": 5.0, "rewrite": 10 / 3, "retry": 5 / 3, "total": 10.0}


@pytest.mark.parametrize("runs", [{}, {"a": [], "b": []}])
def test_load_run_rejects_ambiguous_files(tmp_path, runs):
    p = tmp_path / "docs.json"
    p.write_text(json.dumps({"runs": runs}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_run(p)


@pytest.mark.parametrize("run, expected, multi, retried", [
    ("20261219003724", {"draft": 29_610, "rewrite": 32_228, "retry": 5_682, "total": 67_520}, 22, 5),
    ("20261219022222", {"draft": 31_744, "rewrite": 14_928, "retry": 0, "total": 46_672}, 15, 0),
])
def test_committed_load_runs_reproduce_article_figures(run, expected, multi, retried):
    run_id, docs = load_run(ROOT / "ops" / "reports" / f"load-{run}" / "docs.json")
    s = split_analyst_tokens(docs)
    assert run_id == f"load-{run}" and s.applications == 48
    assert {k: round(v) for k, v in s.per_application().items()} == expected
    assert (s.multi_round, s.retried) == (multi, retried)
