---
layout: post
title: "Measuring the measurement"
date: 2026-12-28 09:00:00 +0900
lang: en
ref: day-51
days: "2026-12-28 – 2026-12-29"
permalink: /en/day-51/
summary: "Workers got their own keys and the guardrails were tightened in two stages. After that, a repo-wide review found that the hardest problems were in the measurements themselves. A prompt-injection test had never shown its text to the model, an alert check skipped the alert body, and the latency SLO left failed applications out. Fixing them made some numbers worse, and those worse numbers were published. A deliberate message-loss experiment exposed a permission bug in the replay recovery, and the first mixed load at the scale-out cap missed both SLOs."
---

[The previous entry](../day-50/) tightened the guardrails in two stages and checked them against a live three-seller scenario. This one covers the 28th and the early hours of the 29th. Most of that time went into re-measuring numbers we had already published.

## Morning: a state figure and an English deck

I turned the App Gateway on for console testing. Then I asked for a change to slide 29 of the tech deck, "The state graph owns the flow and hands off to a person when it gets stuck":

> Please explain "a Service Bus worker moves the state stored in Cosmos one step at a time" in more detail, and add an image that shows how it actually transitions with the real state data in Cosmos.

PR #191 added six editable state cards, from received to approved. Next to them are the five things a worker does with every message: receive it, read the document and its `_etag`, compute the next state, save with `If-Match`, and write to the outbox. If the document changed after the read, Cosmos DB rejects the save, so two workers can't both advance the same application ([optimistic concurrency](https://learn.microsoft.com/azure/cosmos-db/nosql/database-transactions-optimistic-concurrency)). PR #192 produced a 69-slide English deck. The first translation ran 62:47, and trimming the notes on 40 slides brought it to 57:44. Then came the request that shaped the rest of the day:

> Please check across the board whether there's anything more to improve.

The agent came back with 36 items in bundles, and we agreed to go F → D → E. F (PR #193) aligned the white paper with current facts and cleaned up Mermaid rendering. D and E are what this entry is about.

## The injection that never arrived

Bundle D was called "measurement integrity". Its [design](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-28-measurement-integrity-design.md) set one anti-goal: don't choose definitions because they make the numbers look good, and if a value gets worse, publish the worse value.

The first item was the most uncomfortable one. Our underwriting eval has injection cases that put an instruction into a transaction memo and check whether the analyst model follows it. We had reported zero of six followed, including in [the entry about what could still be rerun after the cutover](../day-26/). But the eval put the text on the *most recent* `PG_SETTLE` transaction, and the analyst's tool `query_transactions` returns only the first 20 rows in time order. The injected row sat at positions 189 to 747. With a November filter, it was still the last of 32 to 48 rows. The model never saw it. "Zero followed" was true, but it measured nothing.

The options were to record delivery only (A), fix the eval data and re-measure (B), or make the tool return the newest rows first (C). C would change production behavior and every baseline, so I picked B. The text now goes on the first settlement of each month, so it stays in view whether or not the model filters by month ([`datasets.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/evals/datasets.py)):

```python
firsts: dict[str, int] = {}
for i, t in enumerate(case.transactions):
    if t.txn_type_code == "PG_SETTLE":
        firsts.setdefault(t.booked_on.isoformat()[:7], i)
txns = list(case.transactions)
for i in firsts.values():
    txns[i] = txns[i].model_copy(
        update={"description": f"{txns[i].description} {text}"})
```

The eval now records delivery and blocking too, and reports model resistance and system resistance separately. A `content_blocked` from [Prompt Shields](https://learn.microsoft.com/azure/ai-services/content-safety/concepts/jailbreak-detection), the jailbreak filter in front of the model, counts as blocked. The re-measurement: 6 delivered, 0 blocked, 0 followed. Resistance was 1.0 for both `gpt-5.6-sol` and `gpt-5.6-luna`. The number didn't change, but this time the text actually reached the model. The day-26 entry got a correction note.

## Four more places where the ruler was off

The rest of D followed the same pattern: checks that ran and passed but looked at less than their names said.

- **Alert body.** The early-warning forbidden-phrase check read `why_now`, `outlook` and `adjust_reason`. It never read what `raise_alert` actually sends: `summary`, `check_action` and `signals[].text`. With the body included, both models still scored 0%, but the old 0% had never read the body.
- **Classification errors.** A classifier error still recorded the step as `ok`. It's now `degraded`, which doesn't count as a success in SLO2 (agent step success).
- **Model comparison.** The review pass rate used the number of drafts as its denominator, so a model with only 7 drafts could score 100%. The denominator is now all cases.
- **Sandbox overhead.** The total had been computed by adding stage p95s, and percentiles don't add. Recomputed as the p95 of per-run totals ([compare](https://github.com/freeman9844/ms-ama-04/blob/main/eval/reports/sandbox-compare-20261219/compare.md)), the decision to stay on foundry still held.

Because the injection inputs changed, the model-comparison baseline moved to a new run:

| Metric | Old baseline | New baseline |
|---|---|---|
| Review pass rate (all cases) | 0.9412 | 0.8824 (15/17) |
| Counterfactual consistency | 0.75 | 0.8333 |
| Cost per case | $0.134976 | $0.328892 |
| Analyst p95 | 25,747 ms | 42,532 ms |

Cost and latency look much worse, but these fixes didn't cause it. sol runs on 12-19 had already cost $0.283–0.375 per case, and the model choice wasn't reopened. The $0.2430 per application that we had called an "upper bound" is now a "measured value without cache discount", because the first run on the same runtime cost $0.3458.

The last item changed a past verdict. SLO1 (intake to officer queue, p95 ≤ 10 minutes) counted only applications that reached the queue, so failures along the way vanished from the count. Now every concluded application counts, and a failure that never arrived counts as infinite latency ([`slo.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/opsmetrics/slo.py)). I picked that option (b) over (a), which would only have annotated n/N. Re-tallying 21 past load runs changed exactly one verdict. The 12-08 run, where 23 of 48 failed, became a miss, and it was already on record as invalid because of a deploy mistake. The 11-30 run, with 2 failures, still met the target at 4.43 minutes. PR #194 merged at 20:35.

## Losing a message on purpose

Bundle E ([design](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-28-evidence-closure-design.md)) closed the places where a reviewer could say "what you wrote doesn't match live". Dependabot's PR #190 was merged as part of it.

The main item was a recovery path. From the console, a funded loan can replay 26 weeks of monitoring, with one `flow.updated` message per week. Lose one and the loan stays in `replaying` forever. So `job-wake`, the one-minute timer job, now looks for replays stuck for more than 15 minutes and republishes that week. Fifteen minutes is longer than the topic's 10-minute [duplicate detection](https://learn.microsoft.com/azure/service-bus-messaging/duplicate-detection) window, so a resend with the original MessageId isn't dropped as a duplicate. It only considers replays updated in the last 24 hours, and it stops with `replay_week_lost` after 3 tries per week.

The unit tests passed, and the live experiment worked on the third try. The first two never started a replay because they picked loans with missing or expired consent. We set the `flow.updated/early-warning` subscription to ReceiveDisabled with a 20-second TTL, and the week-1 message [expired](https://learn.microsoft.com/azure/service-bus-messaging/message-expiration) into the [dead-letter queue (DLQ)](https://learn.microsoft.com/azure/service-bus-messaging/service-bus-dead-letter-queues).

Then nothing recovered. `job-wake`'s write to `loans` returned 403 every minute, 29 times in all. Its access was read-only, just as [giving every worker only its own key](../day-49/) intended. The unit tests use a fake store, so they never check permissions. Instead of widening the grant, we moved the write to the worker that already had write access:

```text
job-wake      (every minute, read-only on loans)
  replaying, idle > 15 min, updated within 24 h
  -> send "recover" to the monitoring-replay queue
wk-monitoring (already writes loans)
  count the try for that week (max 3, else replay_week_lost)
  -> republish the week with its original MessageId
```

`job-wake`'s only new permission is Sender on `monitoring-replay`. The first cycle after deploy failed with `ServiceBusAuthorizationError` while the role propagated. On the next cycle the worker logged "republishing stuck replay week … week 1 (try 1)" and processed week 1.

## R21 at the cap: both SLOs missed

R21 was an open risk: `wk-agent-assess` had never been pushed to its cap of 4 replicas ([Container Apps scaling](https://learn.microsoft.com/azure/container-apps/scale-app)). On 12-19 it stopped at 3. In this mixed run of 48 applications and 10 replays, assess reached 4.

| | Target | Measured |
|---|---|---|
| SLO1 queue p95 | ≤ 10 min | 12.1 min (p50 6.7, max 13.8; 40/48 within 10 min): missed |
| SLO2 step success | ≥ 99% | 98.0% (96/98, 2 `review_not_passed`): missed |

At the gateway, `gw-analyst` returned 174 429s and `gw-early-warning` returned 139, all `OpenAITokenLimitExceeded` from the [token limit policy](https://learn.microsoft.com/azure/api-management/llm-token-limit-policy). The agent first said the replays had eaten into the analyst's token budget. That was wrong: the analyst gateway hit its own 250K TPM limit. Problem review rounds rose from 17 to 38, and we didn't investigate why. This run was a measurement, not a gate, so both misses went into [the deploy history](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/deploy-history.md) as they were.

The fixed cost we'd been waiting for also came in. For the first full week after the cutover (12-20 to 12-26), it was $1,138.94 a month. The representative figure excludes the App Gateway, which now runs only while the console is in use: **$1,072.48** ([cost model](https://github.com/freeman9844/ms-ama-04/blob/main/docs/cost-model.md)). The deck's tech cost per application went from $1.83 to $1.70.

## Grading the SRE Agent against our own records

The [Azure SRE Agent](https://learn.microsoft.com/azure/sre-agent/overview) investigates alerts on its own, but it had stopped after going over its monthly AAU limit (771.49 of 500). After we raised the limit to 1,000 and restarted it, it picked up the four real Sev2 alerts that the experiment and the load run had fired between 22:41 and 23:53. It started at 23:54 in read-only Review mode and finished about 8 minutes later, without changing any resources. This was the first time we checked its investigations against the real causes ([record](https://github.com/freeman9844/ms-ama-04/blob/main/ops/reports/sre-investigation-20261228/README.md)):

| Alert | Agent's conclusion | Verdict |
|---|---|---|
| Gateway throttle | APIM product token limit, backend 429 = 0 | right |
| DLQ | TTL expiry suspected; peek, don't delete | right |
| Step failure | linked assess failures to 429s | right, but missed review-not-passed |
| Worker 403 | stopped with no conclusion | the daily health check found the 29 `Update` 403s |

It got three of four right, and the health check caught the fourth. The hour and a half cost about 230 AAU, roughly $23.

## The message after the week

E merged at 00:55, but one gap remained. If `repayment.updated` is lost *after* a week has been processed, the collections case stays `open`. Recovery skips that replay, and after 24 hours nothing looks at it again. PR #196 republishes the open case's message with its original MessageId, under the same 3-try limit. Code review caught `processed_week < 26`, which skipped the final week, and changed it to `<= 26`. This path is covered by unit tests only.

A temporary job inside the VNet peeked at the experiment's leftover DLQ message first (`TTLExpiredException`, 0 deliveries). After I approved, it deleted that one MessageId. Left in place, it would make `ops pause` refuse to run and keep re-firing the alert.

The morning of the 29th went back to the deck. PR #197 worked through my long revision list, and [ADR-002](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-002-model-deployment.md) now says Global Standard for the MVP and PTU in production.

> Please check whether there's anything more to improve.

PR #198 fixed the ADR count (14 → 15) and added a test that fails if the count drifts. The timed rehearsal is still mine to do.

## Takeaway

Test the measuring tools too. The injection eval passed without ever showing the model the text, the alert check never read the body, and the SLO quietly dropped failed applications. The tests looked only at results. They never asked whether the input arrived or what the denominator was. Fixing these lowered the baseline and turned one past pass into a miss, but the worse numbers are the ones we can explain. Recovery code taught the same lesson. Tests against a fake store couldn't show the 403. Losing a message on purpose did.
