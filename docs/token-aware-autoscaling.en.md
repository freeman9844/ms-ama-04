# When Autoscaling Makes AI Agents Slower: Lessons from Azure Container Apps and Token-Based Rate Limiting

> This English article is a separate manuscript, with a different title and structure from the [Korean edition](token-aware-autoscaling.md). The per-application analyst token figures in the Korean edition (29,610 draft, 32,228 rewrite, 46,672 in the second run) are reproduced from the committed load-run records in the [token reproduction report](../ops/reports/token-rewrite-20261219/report.md).

In a load test of our AI-assisted lending workflow on Azure, all 48 synthetic loan applications reached a human officer's queue within our ten-minute target. Then I opened the AI gateway logs for the same interval and found **447 HTTP 429 (Too Many Requests) responses**.

As messages accumulated in Azure Service Bus, Azure Container Apps scaled the assessment worker out to seven replicas. We could now run 14 assessments at once. Across all seven replicas, though, the analyst agent still had the same 250,000 tokens per minute to spend.

When a queue grows, adding workers seems like a reasonable response. But what if the existing workers are already waiting to retry calls that hit the token limit? Would another worker shorten the wait or just add more requests competing for the same budget?

## One message, many calls

When a worker picks up a credit assessment request from the queue, an analyst agent examines cash flow, calls tools to look up supporting transactions, and writes an opinion. A reviewer checks whether the evidence supports the claims. If the reviewer sends a claim back, the analyst gets another turn. A human officer makes the lending decision.

From the perspective of Azure Service Bus, an assessment attempt starts with one message. From the perspective of the model gateway, it can be a long conversation.

![KEDA scales Container Apps workers with Service Bus queue depth. The Foundry analyst's model calls share one API Management limit of 250,000 tokens per minute across all replicas.](diagrams/token-aware-autoscaling.drawio.png)

*Figure 1. Simplified analyst path. Solid arrows trace the work; dashed arrows show how queue depth drives scaling. The gateway's token budget stays fixed as replicas come online.*

Two settings in our Azure Container Apps deployment happened to be `2`. They controlled different things:

- **Scaling target.** The `azure-servicebus` KEDA rule set `messageCount` to `2`. For a queue depth of 13, the uncapped target is `ceil(13 / 2) = 7` replicas. That's a target, not a count of running replicas.
- **Worker concurrency.** Each replica ran two receiver threads. Each fetched one message at a time (`max_message_count=1`) and processed it before fetching another. Seven running replicas could therefore handle 14 assessments concurrently. Changing `messageCount` alone wouldn't change the number of threads.

Microsoft Foundry routed the analyst's model calls through Azure API Management (APIM). Here's the inbound policy on the analyst's APIM product, with the deployed value substituted for the template parameter:

```xml
<llm-token-limit
    counter-key="@(context.Product.Id)"
    tokens-per-minute="250000"
    estimate-prompt-tokens="false"
    remaining-tokens-header-name="x-ratelimit-remaining-tokens" />
```

The key was the **product ID**. All replicas shared the analyst's 250,000 tokens per minute (TPM). The reviewer used a different product with 50,000 TPM. These were gateway limits we set, not guaranteed model capacity. Adding a replica bought us two assessment slots and zero additional TPM.

## The queue could tell us how much work was waiting, but not why

When APIM throttled a call, the effect on the queue depended on **where the retry happened**.

**Inside the HTTP client**, an assessment request that returned 429 could be retried up to three times. The client waited the longer of its exponential delay (1, 2, then 4 seconds) and the numeric `Retry-After` value, which our code capped at 10 seconds. The receiver thread stayed occupied throughout.

**At the workflow level**, a transient failure could trigger another assessment attempt via a scheduled Service Bus message. Consecutive transient failures meant waits of 60 and 120 seconds, for at most three attempts in total. The worker could process other messages during those waits.

Only the first kind of wait tied up a receiver. As applications kept arriving, that distinction mattered:

```text
Gateway throttles requests
    → assessments spend longer waiting to retry
    → fewer worker slots become available
    → incoming messages accumulate
    → the scaler starts more replicas
    → more assessments compete for the same token budget
```

The detail I missed was that **client backoff changes the signal the scaler sees**. From queue depth alone, a fleet waiting on the gateway can look like a fleet short of compute.

We checked that explanation against three signals: KEDA events in `ContainerAppSystemLogs_CL` and one-minute maxima of Azure Monitor's `Replicas` metric, overlapping `started_at`–`ended_at` intervals for assessments, and `OpenAITokenLimitExceeded` errors in APIM. We counted concurrent assessments from those intervals, not by assuming every slot was busy. The evidence was consistent with the loop; it didn't isolate the effect of each step.

## What happened to 48 applications

We submitted 48 synthetic applications in each run, using the same runtime image. Between runs we lowered `maxReplicas` for the assessment worker from 20 to four. With two slots per replica, that put a ceiling of eight concurrent assessments on this worker configuration.

| What we measured | First run | Second run |
|---|---:|---:|
| Configured maximum replicas | 20 | 4 |
| Peak replicas observed | 7 | 3 |
| Peak concurrent assessments observed | 14 | 6 |
| Analyst gateway HTTP 200 responses | 734 | 536 |
| Analyst gateway HTTP 429 responses | 447 | 7 |
| Peak HTTP 429 responses in one minute | 87 | 7 |
| Assessment attempts that failed because the analyst was unavailable | 2 | 0 |
| Assessments completed on the first attempt | 43/48 | 48/48 |
| Successful agent-stage attempts | 96/101 | 96/96 |
| Applications that reached a human officer | 48/48 | 48/48 |
| Time from submission to officer queue, p95 | 6.2 min | 2.7 min |
| Estimated AI cost per application | $0.3458 | $0.2430 |

Sources: [first load test](https://github.com/freeman9844/ms-ama-04/blob/main/ops/reports/load-20261219003724/scale-pause.md) and [repeat test with the scaling analysis](https://github.com/freeman9844/ms-ama-04/blob/main/ops/reports/load-20261219022222/scale.md). The cost estimates use token prices without cache discounts, not invoiced amounts.

Among the analyst gateway's 200 and 429 responses, the share of 429s fell from `447 / (734 + 447) = 37.8%` to `7 / (536 + 7) = 1.3%`. That denominator counts HTTP requests, including retries. It tells us nothing directly about the proportion of applications that failed. In the second run, all seven 429s fell within 12 seconds and the client recovered without a single assessment retry.

The first run's `96/101` counts a different unit. We logged 48 successful transaction classifications and 48 successful assessments. Five additional assessment attempts failed: two exhausted retries calling the analyst and three failed review. All 48 applications eventually reached an officer. A dashboard showing only that final outcome would have hidden both the retry load and the time it cost.

## The fix we couldn't take credit for

We had a reason to try eight concurrent assessments. In an earlier test on a different runtime, we had seen eight in flight, 60 throttled requests, and no analyst availability failures. That gave us a starting point for a protective limit, not an optimal operating point.

On the repeat run, the queue never grew enough for KEDA to request more than three replicas. Even if we ignore every 429, the analyst gateway recorded **15.3 HTTP 200 responses per application** in the first run (`734 / 48`) versus **11.2** in the second (`536 / 48`). Those are request counts, not token counts. Holding the number of applications constant hadn't held the downstream workload constant.

The number of assessment rounds with issues fell from [41](../ops/reports/load-20261219003724/report.md) to [17](../ops/reports/load-20261219022222/report.md). Not all of them reached the reviewer. In the first run, five rounds failed the grounding check and two failed on the analyst call. Median assessment time fell from 100.2 seconds to 64.7 seconds. Shorter assessments freed slots sooner, and the queue stayed shorter.

We kept the cap. It ruled out a repeat of the 14 simultaneous assessments on that configuration. We also changed the report. We couldn't attribute the latency improvement, the drop in 429s, or the lower estimated cost to a cap that never constrained the workload.

For a performance review, I now want the **uncapped target** alongside the configured limit. With `messageCount=2`, eight queued messages imply four replicas. The ninth is the first to imply five. Both depths can produce a graph showing four replicas under the new cap. Only the second asks for more than the cap allows. If you reconstruct that target from sampled queue depth, label it as an estimate: a short peak can fall between samples.

## A token budget is a rate, not a replica count

Here is the calculation I would bring to a design review. The workload figures below are illustrative, not measurements from those 48 applications.

Suppose the analyst has the same 250,000 TPM gateway budget. We choose to leave 20% unused for bursts, giving us a planning budget of 200,000 TPM. Suppose a completed assessment consumes an average of 20,000 analyst tokens across all of its calls, including rewrites. Count only tokens charged to that product, and include the work spent on unsuccessful attempts in the total before dividing by completions.

```text
200,000 analyst tokens/minute ÷ 20,000 analyst tokens/assessment
    = 10 assessments/minute
```

If applications arrive at 12 per minute for a sustained period, we're short by roughly two assessments every minute at that planning budget. Even an unlimited supply of workers won't close that gap. We can reduce the tokens each assessment needs, obtain more usable capacity, or accept a longer wait. Each choice has an owner and a cost.

At six completions per minute, the average token demand fits. For a stable workload, Little's law gives us a second estimate: average busy slots equal completion rate times mean slot time per completion. Sum the time spent in all attempts, excluding waits between scheduled attempts when the slot is free. With a healthy mean of 30 seconds, that's `6/min × 0.5 min = 3` busy slots on average. That doesn't establish a safe maximum. Several assessments can start together and spend most of their tokens in the same few seconds.

There's a trap in that calculation. Substitute the time an assessment spends **while throttled** for its healthy duration and the arithmetic will suggest more slots precisely when more callers may be the problem. That's why it matters to separate time waiting to retry from time doing useful work.

What I learned from these tests is that **scaling workers and controlling the rate of model calls are separate design decisions**. Capping replicas at four limited us to eight assessments in flight. It couldn't tell us how many model calls those eight assessments would make in a minute or how many tokens they'd consume. An opinion that passes review on the first try occupies one slot. So does one that takes several rewrites.

## Three questions before adding workers

1. **What does one queued message cost downstream?** Trace a short job and a difficult one through tool calls, review, and retries. Find the budget they actually share.
2. **Where is the wait?** If the oldest message is getting older while the gateway has headroom and all slots are busy doing useful work, try more workers. If retry time is climbing and completions are flat, investigate the shared limit first.
3. **Did the change ever constrain the workload?** Record the demand the scaler saw alongside the limit you set. If the two never met, keep the result, but don't sell it as evidence for the change.

The next time someone shows me a growing queue, I'll ask what the busiest worker did in the last minute. If it spent that minute waiting for the same permission every new worker will need, I know where to look before buying more compute.
