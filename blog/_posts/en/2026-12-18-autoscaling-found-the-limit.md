---
layout: post
title: "Autoscaling found the limit"
date: 2026-12-18 09:00:00 +0900
lang: en
ref: day-44
days: "2026-12-18 – 2026-12-19"
permalink: /en/day-44/
summary: "The Durable Functions orchestrator came out, replaced by Service Bus queues and Container Apps workers that scale to zero. The live cutover terminated 349 running Durable instances and moved 349 consents to the new format. In the first load run, autoscaling pushed concurrent analyses to 14 and set off gateway 429s. A cap went in and the rerun looked better, but the record says the cap wasn't why."
---
[The last entry](../day-43/) ended with Rust set aside for the real causes, six candidate models measured, and the analysis model left as it was. The "performance and stability" question rested for a day and came back in a different shape on the night of the 18th.

> /superpowers:brainstorming Please review whether the agent could be improved to an Azure Container Apps Sandbox and Azure Service Bus structure instead of Durable Functions.

## What "like a production environment" means

Again the agent asked why first.

> A setup that's more like an agent production environment.

It asked once more what that meant, and I answered:

> Serverless, with automatic scaling under load when needed.

That line became the yardstick. Until then, Durable Functions ran the application journey and the consent lifecycle inside one Functions app, and agent calls ran as activities inside it. Light state transitions and multi-minute analysis calls shared one instance pool, so there was no way to scale each agent separately. And the state graph was tied to Durable's replay rules, so code like [a version branch for replay compatibility](../day-37/) kept piling up.

The agent laid out three options.

- A: Keep Durable only for the state graph and move just the agent steps to Service Bus and Container Apps workers. This was the agent's recommendation.
- B: Remove Durable entirely.
- C: Keep the structure and move only code execution to Sandboxes.

I chose B. The ADR later recorded why the other two were rejected: A means running two runtimes, Functions and Container Apps, side by side, and C doesn't give per-step autoscaling.

B called for one more decision. To use a Private Endpoint, Service Bus has to be Premium, and Premium costs about $22 a day. I chose to keep Premium but delete the namespace with `ops pause` whenever there's no demo. Then every scheduled message vanishes during a pause, which gave the principle: Cosmos documents are the source of truth, and Service Bus is a delivery channel that can be emptied at any time. The agent also asked how to handle consent withdrawals during a pause. I chose to have the console write to a command inbox in Cosmos and let the job that runs every minute process it without the bus.

The design document kept these decisions.

- A pause first blocks console writes, then drains the queues and the outbox. If they don't empty in time, it refuses.
- Post-loan handlers are moved, not rewritten.
- Rollback is only possible until Functions are deleted.
- Every app has a minimum of 0. If the first SLO fails, only the journey worker goes to a minimum of 1.
- To switch analysis code to Sandboxes, each path gets two runs. The review pass rate must not drop by 5 points or more, safety must not get worse, and p95 must not rise by more than 20%.

Once the design was approved, an 18-task plan followed, and it ran through the night with a separate implementer agent and reviewer agent for each task. There are five workers: the journey state machine, data assembly, analysis and review, the consent lifecycle, and a monitoring worker that took over the post-loan handlers. All of them scale from 0 to N with KEDA. Timers and resends are handled by the one-minute job.

## Five workers and the message rules

KEDA is the event-driven autoscaler built into Container Apps. It looks at how many messages are waiting in a queue and sets the replica count. With "2 messages per replica", 6 waiting messages means a target of 3 replicas, and an empty queue goes to 0 ([scale rules](https://learn.microsoft.com/en-us/azure/container-apps/scale-app)).

| Worker | Scale rule | Max replicas | Size |
|---|---|---|---|
| Journey (`wk-journey`) | 20 messages per replica | 10 | 0.5 vCPU / 1 GiB |
| Data assembly (`wk-agent-assemble`) | 2 per replica | 10 | 1 vCPU / 2 GiB |
| Analysis and review (`wk-agent-assess`) | 2 per replica | 20 | 1 vCPU / 2 GiB |
| Consent (`wk-consent`) | 10 per replica | 3 | 0.5 vCPU / 1 GiB |
| Monitoring (`wk-monitoring`) | 5 per replica | 5 | 1 vCPU / 2 GiB |

The journey worker, which only moves state, takes 20 messages per replica; the analysis worker, which calls a model for minutes at a time, takes 2. Under Functions, both shared one instance pool capped at 40.

Duplicate delivery was assumed from the start. The queues keep [duplicate detection](https://learn.microsoft.com/en-us/azure/service-bus-messaging/duplicate-detection) on for an hour, and message IDs take the form `<application>:<step>:<attempt>`, so if the same step is sent twice the bus drops one. The next step is decided by one pure function, `transition(doc, event, now)` in [`graph.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/orchestrator/journey/graph.py). It does no I/O and reads no clock, so the same input always gives the same result. The full decision is in [ADR-014](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-014-servicebus-aca-runtime.md), which supersedes the Durable decision in [ADR-001](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-001-orchestration.md). The [design doc](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-18-durable-to-servicebus-aca-design.md) is in the repository too.

## A cutover that moved 349

The live cutover was the morning of the 19th. The first `ops resume` failed at 8:17. A Sandbox Group only links to an Express environment, and ours used the Consumption profile. The production path still ran code on Foundry, so the link was removed, and the rerun at 8:28 passed.

At 8:51, `ops cutover` finished in 155 seconds. It terminated 349 running Durable instances and moved 349 live consents to the new format. There were 0 applications waiting for an officer or stuck mid-step, and 0 conflicts. The Functions app was stopped, not deleted. All 34 smoke checks passed. One application took 193 seconds on the new path to reach officer approval, and the deletion proof for an immediate consent expiry took 42 seconds. KEDA, going through the Private Endpoint, moved all five workers 0→1→0.

Two things went wrong. From 8:22 to 8:45, a new console revision came up with the new environment variables on the old image and couldn't start, failing with `KeyError: 'QUEUE_ENDPOINT'`. And each run of the one-minute job wrote about 470 KB of Azure SDK INFO logs. Over a day that's about 0.68 GB, a third of the 2 GB daily log cap. With the loggers lowered to WARNING, it became 0.84 KB, two lines, per run.

In [`logsetup.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/runtime/logsetup.py), app loggers stay at INFO, and only SDK and transport loggers that dump whole headers, such as `azure`, `urllib3` and `httpx`, go down to WARNING. When Log Analytics hits its [daily cap](https://learn.microsoft.com/en-us/azure/azure-monitor/logs/daily-cap), ingestion stops, and if logs cut out on a load-test day the measurement can't be trusted.

## The limit autoscaling found

At 9:37 came the 48-application load run.

| Item | Result |
|---|---|
| SLO1 p95 (intake → officer queue, target 10 min) | 6.2 min, 48/48, met |
| SLO2 agent step success (target 99%) | 95.0% (96/101), missed |
| Failures | 3 review not passed, 2 analysis call failures |
| AI cost per application | $0.3458 |

The two analysis call failures were the new runtime's fault. The analysis worker scaled to 7 replicas, each taking two messages, so 14 analyses ran at once. Under Durable it had been 8 to 9. The gateway's analyst token limit returned 429 447 times (up to 87 a minute), and two applications used up their retries and failed. Autoscaling did exactly what we wanted, and that's how it found the limit behind it first.

The analysis worker's max replicas went from 20 to 4, holding it to 8 concurrent, and the run was repeated: p95 2.7 min, SLO2 100% (96/96, all 48 passing on the first try), $0.2430 per application, 7 429s, and 0 duplicate executions.

Then a review caught one sentence in the docs. We had written that the cap reduced the 429s. But in the rerun, the analysis worker only reached 3 replicas. It never touched the cap of 4. Things improved because the queue was short, and the cap itself was never tested.

In numbers: the analysis worker's KEDA target is "analysis queue length ÷ 2", and in the rerun that value never went above 3. With max replicas at 20 the result would have been the same. The change was a single number in `infra/resources.bicep`.

```bicep
{ name: names.wkAssess, role: 'agent-assess', messageCount: 2, maxReplicas: 20, ... } // before
{ name: names.wkAssess, role: 'agent-assess', messageCount: 2, maxReplicas: 4, ... }  // after
```

The 4 came from the December 9 Durable run: 8 concurrent, 60 429s, but 0 analysis failures. In the second run, every 429 fell within a single minute, review rejection rounds went from 41 to 17, and analysis-step p50 went from 100.2 to 64.7 seconds. All of it fits a short queue. The docs now call it "a worst-case cap for when the queue builds up again". The 25-point fairness gap alert by industry was also written down as it was, unresolved.

## What mustn't stop during a pause

Pause and resume were measured too: 907 seconds to pause, 466 to resume. During the pause, withdrawing application B's consent returned 202, and the one-minute job picked it up from the inbox 12 seconds later and produced the deletion proof. Expiring application C's consent immediately produced its deletion proof 13 seconds later. Consent didn't stop without the bus. Application A had a deliberately short review deadline, and as designed its deadline timer didn't fire during the pause. Eight seconds before resume finished, A was escalated and B was marked withdrawn.

Last came a comparison of running analysis code in ACA Sandboxes instead of on Foundry. The isolation test passed: the internet, VNet private IPs and IMDS were all blocked. But across four evaluation runs ($32.95), the small analysis model's review pass rate dropped 11.8 points, past the design's 5-point bar. More important, across 289 analyst runs the calculation tool was called 0 times. The comparison couldn't tell the two runtimes apart, and the default stayed `foundry`. The Sandbox infrastructure was left in place.

## Takeaway

Autoscaling doesn't remove a bottleneck. It moves it to the next place. As soon as the analysis worker could scale, the next limit, the gateway TPM, showed up. And when a number improves, check whether it was the thing you changed. The cap went in and the results got better, but the cap was never reached. "This time we didn't hit it" is honest where "fixed" isn't. Comparisons are the same. If the feature you meant to compare was never used, the comparison tells you nothing.
