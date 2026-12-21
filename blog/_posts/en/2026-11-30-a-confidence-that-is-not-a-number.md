---
layout: post
title: "A confidence that is not a number"
date: 2026-11-30 09:00:00 +0900
lang: en
ref: day-27
days: "2026-11-30"
permalink: /en/day-27/
summary: "The classification model came back to the USD path the same afternoon the cutover post said it was gone. A final review found that evaluation and production retried differently, and a fresh review found a confidence value that passes every threshold check."
---
[The last entry](../day-26/) included a stated limitation among the re-run numbers: USD underwriting classified transactions with rules alone, and on 144 hard bank memos (English descriptions the rule keywords don't match) that meant 22.2% accuracy. It also said there was a condition for bringing a classification model back. That condition turned out to be me, on the afternoon of the 30th:

> Use the Decision-1.1 classification model on the USD path too. USD is the default path.

## Porting the pipeline, not rebuilding it

The semantic pipeline already existed from the KRW product. Rules run first. Only memos they can't label go further: they are pseudonymized, normalized and de-duplicated, then sent to Microsoft Decision-1.1 with a fixed list of choices plus `cannot_tell`. Abstentions, answers below a confidence of 0.7 and errors go to one fallback call to a small general model, `gpt-5.6-luna`. Anything still unknown stays unclassified.

So the work was mostly translation of intent rather than code. The reference phrases for each label were rewritten in English for US marketplace sellers. The cache skips transfers and pseudonymized tokens, as before. And one rule stayed fixed: if anything in the classification step throws, underwriting continues on the rule labels and records the error. Classification can make a decision better informed; it can't block one.

## What the design settled first

Before porting anything, the [design doc](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-11-30-usd-decision-classify-design.md) laid out three options.

| Option | What it does | Verdict |
|---|---|---|
| A. Decision only | Memos it can't call stay unclassified | Simple, but low-confidence memos stay as they are |
| B. Decision + fallback (chosen) | Port the KRW structure to USD | Matches the original ADR-005 design; adds one agent and more Foundry conversations to clean up |
| C. General model only | Don't use Decision | Doesn't meet the request to use Decision-1.1 |

The same doc listed what the feature must not do. Semantic classification must not tilt anything toward approval, so DSCR (how many times operating cash flow covers debt payments) and the buffer use the **lower** of the rules-only value and the adjusted one. Real names and account numbers go neither to the model nor to the cache, and Foundry conversations created by fallback calls are recorded so they can be deleted. Cache keys carry a pipeline version, `semantic-usd-v1`, so labels from the KRW era never mix in.

The call path is worth writing down too. Decision-1.1 isn't a chat model but a classification endpoint (`POST /providers/microsoft/v1/systemone`): the body carries the question and the choices (`type: choice`, with a reference phrase per label), and the answer is one choice plus a confidence. Calls go through the API Management gateway, which validates the Entra token, limits each calling app to 120 calls per 60 seconds and records call counts as a metric. The client runs at most 8 calls in parallel, each with a 20 second timeout. The reasoning is in [ADR-005](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-005-classification-model.md) and the code in [`txn_classify.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/agents/txn_classify.py).

## What the numbers say, and what they don't

The agent re-ran the classification evaluation on USD data, with the rules alone and the production setup side by side on the same answers.

On the 144 hard memos, accuracy went from 22.2% to 84.7%. Over all 9,737 transactions it went from 98.85% to 99.77%, and macro F1 from 0.778 to 0.920. The production setup made 88 model calls for ten applications: 82 to Decision-1.1, plus 6 fallbacks. The whole run cost less than a quarter of a cent.

The remaining errors were more interesting than the gains. Four social-insurance memos, things like a pension contribution and a health plan premium, were labelled `tax`. The model wasn't confused; the label list has no social-insurance label, and the closest one maps to `tax`. Two memos from high-cost lenders stayed unclassified, and those are the ones that matter, because only `loan_repayment` and `high_cost_lender` change the debt service in DSCR. That's also why a label-accuracy number isn't a DSCR number, and the [limitations page](https://github.com/freeman9844/ms-ama-04/blob/main/docs/limitations.md) now says so.

The cost split is interesting too. The 82 Decision-1.1 calls cost $0.001004; the 6 fallbacks cost $0.001434. Nearly fourteen times fewer calls, yet the fallback side cost more. Decision-1.1 charges $0.042 per million input tokens and nothing for output (per the November 17 announcement). Per application that's about $0.00024. So if cost ever matters, the number to watch is the fallback rate, not the Decision call count.

## The retry that only evaluation had

Before merging, a final review compared the evaluation path with production line by line. They called the same client, but not in the same way. In evaluation, the HTTP transport retried throttled and gateway errors (429, 502, 503, 504) up to three times and metered every attempt. In production, the client didn't retry at all. Under load, a throttled call in production would go straight to the fallback model, so the 7.3% fallback rate we were about to publish would have understated production.

The fix went in both directions. The production client now retries the same codes with the same 2, 4 and 8 second backoff. The evaluation backend turns the client's own retries off, because its transport already retries and counts each one; otherwise every throttled call would be retried twice.

```python
DECISION_RETRY_STATUS = frozenset({429, 502, 503, 504})
DECISION_BACKOFF_S = 2.0
# wait 2, 4, then 8 seconds between attempts
self._sleep(DECISION_BACKOFF_S * 2**attempt)
```

The evaluation log shows why this matters. During the run, Decision-1.1 was throttled and retried 13 times, and after retries there were zero final errors. Without retries in production, some of those 13 would have gone to the fallback, raising the fallback rate and the cost together.

The same review caught a sentence in the docs. It said the demo seller's one unresolved transfer was labelled as a supplier payment. Nobody had seen that. The database holding applications is reachable only from the private network, and the deploy check had stopped at a 200 on the dependency trace and a passing smoke run. The sentence now says the label wasn't observed, and that the demo's DSCR is unchanged *unless* the label is one of the two that count.

## Reading it like an examiner

In the evening I asked for one more review, as if seeing the repository for the first time. Most findings were wording, but one was a real bug.

The client validated Decision-1.1's answer by checking that the choice was known and that the confidence was a number. JSON from the service can contain `NaN`, and Python's parser accepts it. `NaN` is a float, so it passed. Then the pipeline asked whether the confidence was below 0.7. Every comparison with `NaN` is false, so the answer was treated as confident, and it skipped the fallback. A value that should mean "no idea" was handled as certainty.

The fix is a range check: the confidence has to be a real number from 0 to 1, and booleans are rejected too. The tests send raw JSON bodies, because the HTTP library refuses to serialize `NaN` for you. That's part of why this case had never been tried.

```python
if choice not in CRITERIA:
    raise DecisionError(...)
if isinstance(confidence, bool) or not isinstance(confidence, int | float) or not 0 <= confidence <= 1:
    # NaN fails every comparison, so it would pass the threshold check; stop it here.
    raise DecisionError(f"bad confidence: {confidence!r}")
```

Booleans get their own check because of Python too: `True` is a subclass of `int`, so `isinstance(True, int)` holds and its value is 1. Left alone, an answer of `true` would read as 100% confidence. The tests reject five bodies, `NaN`, `Infinity`, `1.5`, `-0.1` and `true`, and confirm that the edges 0 and 1 are accepted. That Python's standard `json` module accepts `NaN` and `Infinity` by default is in the [official docs](https://docs.python.org/3/library/json.html), under `parse_constant`. You could reject them in the parser instead; here the check sits in the client's validation, the boundary where the value comes in.

A `DecisionError` counts as an error, so such an answer now goes to the fallback instead of being treated as certain. The fix was deployed that evening. Because application documents sit in a private-network database, nobody read the stored labels directly; as before, the check was a 200 on the dependency trace and a passing smoke run.

Two other findings changed the presentation rather than the code. The decision we're asking for, approval to start a shadow-mode pilot and agreement on its pass criteria, used to appear only on the last slides. It's now on the second slide as well. And the white paper, which lived only in the repository, is now published on this site.

## Takeaway

When evaluation and production share a component, they should share its policies too: retries, timeouts and fallbacks decide what a published rate means. And check values against the shape your comparisons assume. `NaN` passes every "is it below the threshold?" test by failing it.
