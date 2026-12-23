# When Autoscaling Makes AI Agents Slower: Lessons from Azure Container Apps and Token-Based Rate Limiting

Here is the most tempting conclusion I could draw from two load tests: “We cut the maximum number of worker replicas from 20 to four, and the number of HTTP 429 responses fell from 447 to seven.”

Every number in that sentence is right. The trouble is the word “and.” I wanted it to mean “therefore.”

On the second run, the worker scaled out to **three** replicas. We could have left the maximum at 20 and the scaler would have asked for exactly the same number. The one setting we changed never came into play.

That left me with two questions. Why had a worker that was doing exactly what we asked of it put so much pressure on our AI gateway? And what evidence would I want before recommending a concurrency limit to another team?

## One message, many calls

We were testing a lending workflow on Azure using synthetic applications. The part that matters here starts when an application is ready for a credit assessment. An analyst agent examines cash flow, calls tools to look up supporting transactions, and writes an opinion. A reviewer checks whether the evidence supports the claims. If the reviewer sends a claim back, the analyst gets another turn. A human officer makes the lending decision.

From the perspective of Azure Service Bus, an assessment attempt starts with one message. From the perspective of the model gateway, it can be a long conversation.

We ran the assessment worker on Azure Container Apps. Its KEDA scale rule targeted two queued messages per replica. Separately, the worker code allowed two assessments to run concurrently per replica. Those two settings happened to have the same value. They answer different questions: how many replicas should the platform request, and how many jobs can each replica start?

The agents in Microsoft Foundry routed model requests through Azure API Management (APIM). We gave the analyst its own APIM product and configured the `llm-token-limit` policy with a budget of 250,000 tokens per minute (TPM). The counter key was the product ID. Every replica drew from that same budget. The reviewer had a separate one.

The 250,000 figure was a limit **we set at the gateway**. It was neither a measurement of the model's physical capacity nor a promise that the backend could deliver that rate. Adding a replica bought us two more places to run an assessment. It bought us zero additional tokens per minute.

## The queue could tell us how much work was waiting, but not why

Imagine two assessments arriving together. The first analyst finds the relevant transactions immediately, writes a short opinion, and gets it through review. The second has to look up another set of transactions and rewrite a claim. Even if their original messages were identical in size, their demands on the analyst's token budget could be very different.

Now imagine the gateway starts returning 429s. A worker backs off before retrying. While it waits, that assessment still occupies a slot. The next message waits longer for a free slot. As new applications arrive, the queue grows. To a queue-based scaler, this looks much like a shortage of workers.

```text
Gateway throttles requests
    → assessments spend longer waiting to retry
    → fewer worker slots become available
    → incoming messages accumulate
    → the scaler starts more replicas
    → more assessments compete for the same token budget
```

The detail I missed in our original design was that **backoff changes the signal the scaler sees**. Waiting is a sensible response for an individual client. Across a fleet, the extra time each client holds a slot can prompt the platform to start more clients. The new clients have no reason to know that the old ones are waiting for permission to proceed.

That was our working explanation for the first run. We could see the scale-out in Azure Monitor, the overlapping assessments in the workflow timestamps, and the token-limit responses in APIM. We hadn't isolated the contribution of each step in the loop. That distinction mattered when we tried to fix it.

## What happened to 48 applications

We submitted 48 synthetic applications in each run, using the same runtime image. Between runs we lowered `maxReplicas` for the assessment worker from 20 to four. With two slots per replica, that put a ceiling of eight concurrent assessments on this worker configuration.

| What we measured | First run | Second run |
|---|---:|---:|
| Configured maximum replicas | 20 | 4 |
| Peak replicas observed | 7 | 3 |
| Peak concurrent assessments observed | 14 | 6 |
| Analyst gateway HTTP 429 responses | 447 | 7 |
| Assessment attempts that failed because the analyst was unavailable | 2 | 0 |
| Successful agent-stage attempts | 96/101 | 96/96 |
| Applications that reached a human officer | 48/48 | 48/48 |
| Time from submission to officer queue, p95 | 6.2 min | 2.7 min |
| Estimated AI cost per application | $0.3458 | $0.2430 |

Sources: [first load test](https://github.com/freeman9844/ms-ama-04/blob/main/ops/reports/load-20261219003724/scale-pause.md) and [repeat test with the scaling analysis](https://github.com/freeman9844/ms-ama-04/blob/main/ops/reports/load-20261219022222/scale.md). The cost estimates use token prices without cache discounts, not invoiced amounts.

Which number would you have put on an operations dashboard? If we had shown only the percentage of applications that reached an officer, both runs would have looked perfect. If we had shown only the 447 throttled requests, it would have been hard to explain how anyone got an assessment at all.

The units explain the difference. The gateway counted individual requests, including retries. Two assessment attempts exhausted their retries when the analyst was unavailable. The other three failed stage attempts were opinions that did not pass review. The workflow tried again, and all 48 applications eventually reached the officer queue. Recovery worked. It also consumed time that the completion rate concealed.

## The fix we couldn't take credit for

We had a reason to try eight concurrent assessments. In an earlier test on a different runtime, we had seen eight in flight, 60 throttled requests, and no analyst availability failures. That gave us a starting point for a protective limit, not an optimal operating point.

On the repeat run, the queue never grew enough for KEDA to request more than three replicas. We counted 17 review rounds that raised issues, down from 41. Median assessment time fell from 100.2 seconds to 64.7 seconds. Shorter assessments freed slots sooner, and the queue stayed shorter. The model and reviewer had done different amounts of work despite the equal application counts.

We kept the cap. It ruled out a repeat of the 14 simultaneous assessments on that configuration. We also changed the report. We couldn't attribute the latency improvement, the drop in 429s, or the lower estimated cost to a cap that never constrained the workload.

I'd now put two columns next to every limit in a performance review: **what we configured** and **what the scaler would have requested without the cap**. If the second number isn't available directly, reconstruct the target from the queue samples and scaling rule, and label it as an estimate. A graph that stops at four replicas doesn't tell me whether the scaler wanted four or forty.

## A token budget is a rate, not a replica count

Here is the calculation I would bring to a design review. The workload figures below are illustrative, not measurements from those 48 applications.

Suppose the analyst has the same 250,000 TPM gateway budget. We choose to leave 20% unused for bursts, giving us a planning budget of 200,000 TPM. Suppose a completed assessment consumes an average of 20,000 analyst tokens across all of its calls, including rewrites. Count only tokens charged to that product, and include the work spent on unsuccessful attempts in the total before dividing by completions.

```text
200,000 analyst tokens/minute ÷ 20,000 analyst tokens/assessment
    = 10 assessments/minute
```

If applications arrive at 12 per minute for a sustained period, we're short by roughly two assessments every minute at that planning budget. Even an unlimited supply of workers won't close that gap. We can reduce the tokens each assessment needs, obtain more usable capacity, or accept a longer wait. Each choice has an owner and a cost.

What if arrivals average only six per minute? Now the budget looks adequate on average. If an assessment occupies a slot for 30 seconds under healthy conditions, six completions per minute require about three busy slots on average. That's a useful starting point for a test, not a recommendation to provision exactly three slots. Several long assessments can start together and spend most of their tokens in the same few seconds.

There's a trap in that calculation. Substitute the time an assessment spends **while throttled** for its healthy duration and the arithmetic will suggest more slots precisely when more callers may be the problem. I would measure time waiting for a token allowance separately from time doing useful work.

## What I would test next

I'd keep queue-based scaling for compute and test a separate decision: **when should a worker be allowed to start more model work?** We implemented a static replica cap. We did not deploy a dynamic token-aware controller.

For a first experiment, I'd use a shared allowance for the analyst product. Before starting an assessment, a worker would reserve an estimated share of the budget. As calls complete, it would reconcile that estimate with measured usage and account for additional rounds. A worker unable to get an allowance should defer the work rather than sleep indefinitely while holding a message lock. The design has to handle expired reservations, duplicate deliveries, and jobs that repeatedly lose out because they're expensive.

That coordination may cost more than it saves. To find out, I'd first run the simpler comparison again. Replay a fixed arrival schedule with enough backlog to drive the scaler's target above four. Alternate capped and uncapped runs over the same mix of applications. Repeat each configuration, recording review rounds and tokens per completed assessment so an unusually easy batch is visible.

On one timeline I'd plot queue age, desired and actual replicas, assessments in flight, analyst TPM, 429s, and completions per minute. I'd judge the result by how many applications reach an officer within the time objective at an acceptable cost and review quality. A limiter can make 429s disappear simply by moving the wait into Service Bus.

## Three questions before adding workers

1. **What does one queued message cost downstream?** Trace a short job and a difficult one through tool calls, review, and retries. Find the budget they actually share.
2. **Where is the wait?** If the oldest message is getting older while the gateway has headroom and all slots are busy doing useful work, try more workers. If retry time is climbing and completions are flat, investigate the shared limit first.
3. **Did the change ever constrain the workload?** Record the demand the scaler saw alongside the limit you set. If the two never met, keep the result, but don't sell it as evidence for the change.

The next time someone shows me a growing queue, I'll ask what the busiest worker did in the last minute. If it spent that minute waiting for the same permission every new worker will need, I know where to look before buying more compute.
