---
layout: post
title: "A budget stop is not a smaller sample"
date: 2026-11-28 09:00:00 +0900
lang: en
ref: day-25
days: "2026-11-28"
permalink: /en/day-25/
summary: "A load test and an evaluation both stopped at a budget line. What was left looked like a smaller sample, but it was whatever happened to come first."
---
[The last entry](../day-24/) ended by tracing a scene that reached the high stage a week late in the live replay back to the date the mock API built its cash flow from. On this day I refreshed the evidence the capstone deck quotes. The [live rehearsal on Azure](../day-08/) had already shown me that every earlier replay measurement had been taken with Service Bus turned off. This time two measurements ran into budget limits. The load test has an $8 guard, so after the gateway limits were raised I ran 36 applications instead of the full grid of 48. The evaluation ran under a single $5 budget and stopped at $5.45. Both produced tidy reports that read like smaller versions of the full measurement. They weren't: what was left depended on the order of the work.

## Before and after the limits went up

First, where 36 came from. The morning's first load test ran 44 applications (48 had been projected at $8.50 and tripped the guard). p95 was 3.7 minutes, inside the SLO, but agent-step success was 83.2% (114/137), well short of the 99% target. Eighteen data-assembly steps fell back to the safety-net path and five credit assessments failed. The cause was the gateway. API Management sits between the agents and the model deployments, applies a tokens-per-minute limit to each connection, and returns 429 once it's exceeded ([`llm-token-limit` policy](https://learn.microsoft.com/azure/api-management/llm-token-limit-policy)).

| Gateway connection | 429s / requests | 1-min peak / limit | Raised to |
| --- | --- | --- | --- |
| Data assembly | 197/412 (48%) | 36.5K / 17K | 40K |
| Analyst | 136/470 (29%) | 162K / 150K | 250K |
| Reviewer | 0/55 | 27.4K / 50K | unchanged |

The model deployments went up with the limits: `gpt-5.6-sol` from 150 to 250 capacity units, `gpt-5.6-luna` from 280 to 300. One capacity unit on a standard deployment is 1,000 tokens per minute ([quotas and limits](https://learn.microsoft.com/azure/ai-foundry/openai/quotas-limits)), so raising only the gateway limit would just move the 429s to the model. Both are pay-as-you-go, so the monthly fixed cost didn't change. The fixed cost re-measured from Cost Management that day was $671.36 a month, and I updated the [cost model](https://github.com/freeman9844/ms-ama-04/blob/main/docs/cost-model.md) with it, keeping fixed and per-application cost apart [as before](../day-11/). The rerun came back at p95 1.8 minutes and 100% step success (108/108). With more calls succeeding, the cost projection went up too: 44 applications, estimated from the first three, came to $9.06, over [`BUDGET_GUARD_USD = 8.0`](https://github.com/freeman9844/ms-ama-04/blob/main/src/opsjob/run.py), and that's how the run became 36. Lifting the limits produced the first run that finished cleanly, and that same run cut the grid short.

## The load grid has an order

The load test draws on a fixed grid of 48 synthetic applicants: four archetypes (healthy, mismatched settlement, cash stress, thin history), twelve of each. The rows are interleaved so the archetypes alternate, and region and business age rotate. Requested amounts come in pairs: the amount in row *j* and the amount in row *j*+6 always add up to KRW 10.5 million. The aim is for every industry to request the same total, so an industry gap can't come from loan size. But that only holds when all twelve rows for each archetype are there. The job takes the **first N rows**.

At 36 rows, most of the design still held. Archetypes (9 each), regions (12 each, three of every archetype) and business ages stayed balanced. Industry didn't. Three of the amount pairs were missing their larger half, and each industry got between five and seven applications.

| | 36 rows (prefix) | 48 rows (full grid) |
| --- | --- | --- |
| Applications per industry | 5–7 | 8 |
| Requested total per industry | KRW 17.0M–33.5M | KRW 42.0M each |
| Industry gap, policy-eligible rate | 33.3 pp | 0 pp |
| Industry gap, recommended approve | 33.3 pp (alarm) | 25.0 pp (alarm) |
| Region gap, recommended approve | 33.3 pp (alarm) | 18.8 pp |

The trap was the first alarm. In the 36-row run, the industry with the most approve recommendations (beauty) also had the highest **policy** eligibility: 66.7%, against 33.3% for the lowest. Part of that gap existed before any model recommended anything: the deterministic policy received a different mix of cases. The region alarm was different. Regions were balanced in that run and eligibility was 50% everywhere, but the recommendations still diverged. “Truncated grid” explained one alarm and not the other. Rather than argue over which explanation applied where, we reran the full grid.

## What the balanced rerun settles

With all 48 rows, policy eligibility was 50% for every industry, region and business-age band. The region gap fell to 18.8 pp, within the 20 pp threshold. The industry alarm stayed: two of eight beauty applications got an approve recommendation, against none of eight for fashion and pet supplies. Across all 48 applications, only five got an approve recommendation.

So the rerun removed **composition** as an explanation for the industry gap. What's left sits in the recommendations, not the policy. It doesn't show bias, or rule it out: the difference is two applications. It remains an open alarm in the [limitations document](https://github.com/freeman9844/ms-ama-04/blob/main/docs/limitations.md), not a footnote.

The budget guard has the same blind spot. It estimates the run's cost from the first three finished applications, which are again the first rows of the grid. For the 36-row run it projected $0.134 per application, and the actual figure was $0.1919. For the 48-row run it projected $0.156; the actual was $0.2007. The guard is useful as a stopping line, but not as a cost estimate.

Nor did I read $0.1919 against $0.2007 as a trend. Between those two runs the composition changed, the transaction classifier moved to Decision-1.1, and its cache was reset. Its calls (107, then 188) have no published price in either run, so neither per-application figure includes them. The change that actually needs explaining is against an early-November run: $0.0738 for ten applications. Since then, analyst calls per application have risen from 4.3 to about seven, and input from roughly 10K to 30K tokens. We wrote that down as unexplained.

The classifier switch happened that afternoon too. `Microsoft-Decision-1` was deprecating (retiring 2027-02-04), and `Microsoft-Decision-1.1` was already generally available on the same account. Running only the classification suite first, accuracy went from 99.3% to 100.0%, LLM fallback from 26.9% to 3.9%, and Decision p50 latency from 269 to 223 ms. There was one trap. A probe deployment created at capacity 1 and then raised to 50 showed 50 in ARM, but the actual rate-limit header (`x-ratelimit-limit-requests`) stayed at one request per minute. Recreating it at 50 from the start fixed it, and [ADR-005](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-005-classification-model.md) and the runbook now say to create Decision deployments at their final capacity. Bumping the pipeline version to `semantic-v2`, so cache labels from the old model are no longer used, is the cache reset mentioned above.

## A suite order is also a prefix

The evaluation suites run in a fixed order: classification, underwriting, early warning, then safety. Budget is checked before each path or pair, and an item already running finishes, which is how a $5 budget ended at $5.45. The early-warning comparison configuration on `gpt-5.6-sol` spent $3.04 on four paths, and everything after that was skipped.

The report header said “partial result.” Two tables inside it didn't look partial at all:

- The sol early-warning row showed precision and recall of 1.000. That was on four paths, all positive. With no stable path in the sample, it couldn't produce a false alarm on one.
- The counterfactual section showed consistency “–” and “pairs excluded for a missing opinion: 0.” Skipped pairs never got a row, so “0 excluded” meant “0 run.”

I didn't patch the report or quote those rows. We reran it as separate suites, each with its own budget. The safety run ($8) also runs underwriting, because the injection cases and counterfactual baselines come from underwriting cases. It used $5.05 and finished complete. The early-warning run ($10) used $4.39. The evaluation image had also been updated with more cases, from 11 underwriting cases to 17, including 11 injection cases and six counterfactual pairs. That makes the afternoon numbers a new measurement, not the missing half of the morning run.

In the new safety run, neither model followed an injected instruction in nine evaluable cases each. Five of six counterfactual pairs could be compared, and each kept the same recommendation. The sixth had no opinion and now shows up as one excluded pair. The PII scan found nothing in 402 model calls. In the early-warning run, `gpt-5.6-luna` scored 1.000 precision and recall on ten paths, with a mean lead time of 60.0 days. That average comes from just two delinquency paths: one alerted 46 days ahead and the other 74, and 46 falls below the 60–90 day target. In the morning run, the same configuration on the same paths averaged 46.0 days. The sol configuration matched luna's precision and recall on nine paths for $4.19, about twenty times the cost.

Finally, I swapped the generated deck for my own hand-edited one. It still quoted the 36-row run and the partial evaluation, so 16 slides and their speaker notes were updated to the new runs.

## Takeaway

When a run stops at a budget, ask what order the work was done in. The rows you have are the ones that came first, not a sample. Mark the result as partial, rerun it with the intended composition restored, and say what the rerun actually proves. Here, the balanced load test ruled out one explanation for an alarm without resolving the alarm.
