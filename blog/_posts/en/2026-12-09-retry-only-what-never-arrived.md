---
layout: post
title: "Retry only what never arrived"
date: 2026-12-09 09:00:00 +0900
lang: en
ref: day-37
days: "2026-12-09"
permalink: /en/day-37/
summary: "After the overload diagnosis we added retries, but only for requests that never reached the server, and only for new journeys. The next run came back at 98.97%, which rounds to 99.0% and still misses 99%. Then we recorded a fairness alert as it was and measured what it meant."
---
Even the invalid run in [the last entry](../day-36/) was useful: its logs showed the failures were overload, not reviews. On the morning of the 9th the agent showed me two ways to handle the overload from the night before. One: wait between credit-assessment attempts with a durable timer, so a retry doesn't run straight into the same overload. Two: retry more at the level of a single model call. The second one had a catch, and the agent spelled it out. A request that timed out waiting for a response may already have put its input into the conversation, so sending it again could duplicate it.

> Apply 1 together with the safe parts of 2.

## Two layers, and what each may retry

At the call level, connection errors (`ConnectError`, `ConnectTimeout`) are now retried with backoff, like 429s, and the analyst and reviewer agents get three retries instead of one. A connection error means the request never reached the server, so sending it again is safe. A 424, a read timeout or a 5xx is not retried. The server may already have the input.

The split came from the previous night's logs. The invalid run had 59 `424 RequestTimedOut` responses from the Foundry model gateway, 11 `httpx.ConnectTimeout` errors and 18 APIM token-limit rejections (`OpenAITokenLimitExceeded`). Before the change, the call function retried only 429s, and the analyst and reviewer agents had a default of one retry where the other agents had three to five. The [design doc](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-09-assess-transient-retry-design.md) also listed a third option, raising tokens per minute (TPM) and the APIM limits, and rejected it. A 424 means the service side is overloaded, so raising our own limits wouldn't clear it; that needed more quota. The general rule for which errors are safe to resend is in the Azure Architecture Center's [transient fault handling guide](https://learn.microsoft.com/azure/architecture/best-practices/transient-faults) and the [Retry pattern](https://learn.microsoft.com/azure/architecture/patterns/retry). The core point is the same: if an operation isn't idempotent, a retry can produce its side effect twice.

At the attempt level, a transient failure (analyst or reviewer unavailable, or the activity itself failing) now waits 60 seconds, then 120, with up to three attempts. A content failure, such as a review that didn't pass, still gets two attempts with no wait. The worst-case extra delay is about 9 minutes, inside the 10-minute p95 SLO.

The wait is a [durable timer](https://learn.microsoft.com/azure/azure-functions/durable/durable-functions-timers), not `time.sleep`. The orchestrator sets the timer and goes to sleep, without holding a worker while it waits. The wait starts at one minute and doubles.

```python
ASSESS_ATTEMPTS = 2        # default attempts (content failures)
ASSESS_MAX_ATTEMPTS = 3    # extended to this after a transient failure
ASSESS_BACKOFF_S = 60
JOURNEY_VERSION = 2

# after the k-th transient failure: 60 s, then 120 s
yield ctx.create_timer(_now(ctx) + timedelta(seconds=ASSESS_BACKOFF_S * 2 ** (k - 1)))
```

The wait doesn't need its own record. It shows up as the gap between attempt start times, so the attempt record format stayed the same.

This only applies to journeys started after the deploy. Durable orchestrations replay their history, and an instance that started under the old rules has to replay the same way. So new instances carry `journey_version` 2, and old ones keep the old behavior. The design doc spelled out what happens without the split. If an instance started before the deploy and hit a transient failure on its first attempt, the new code would create a timer that isn't in the history when it replays. Durable Functions treats that as a nondeterminism error and stops the instance. Why orchestrator code has to be deterministic is in the [code constraints doc](https://learn.microsoft.com/azure/azure-functions/durable/durable-functions-code-constraints), and how to change code while instances are in flight is in the [versioning doc](https://learn.microsoft.com/azure/azure-functions/durable/durable-functions-versioning). The agent also wrote down the price of this: if we ever roll back, the old code can't read version 2 instances. The old start input model rejects unknown fields (`extra="forbid"`), so it won't accept input that carries `journey_version`.

The live run came back at 96 of 97, 98.97%. The report table rounded that to 99.0% and marked it as a miss in the same row, which looks like a contradiction, so the report now shows two decimals when rounding would land on the target. The one failure was a content rejection that passed on its second attempt. The other numbers held up too. Intake-to-queue p95 was 2.9 minutes, no application failed to reach an underwriter, 47 of 48 credit assessments passed on the first attempt, and all 48 reached an officer. AI cost was $13.46, or $0.28 per application (an upper bound that ignores cache discounts). Application Insights recorded no overload errors during the run. There was no overload during the run, so the new retry path was proven by tests, not live. The final review also corrected our story. Retries raise the share of applications that reach an underwriter. They can't raise a success rate that's counted per attempt. The docs now say that.

One more change followed: the connect timeout went from 120 seconds to 10. Even after all three connection retries, a call now ends in about 47 seconds. The arithmetic is simple. The first try and three retries each give up within 10 seconds, with waits of 1, 2 and 4 seconds between them: 4×10+(1+2+4)=47 seconds. The read timeout, which covers waiting for the response, stayed at 120 seconds. Connecting takes seconds, but a model writing a long answer takes longer. We checked the cost as well. A failed attempt uses about 30,000 input tokens, and one extra attempt adds no more than $0.1 per application. That was PR 95.

## Stop early, and say what the alert says

I asked the agent to fix what was left. PR 96 made permanent errors end after two attempts with no waiting: content blocks, 4xx errors other than 408, 424 and 429, the tool-round limit and schema mismatches. Waiting won't fix any of those. The split is made on the error text. An attempt whose record carries `error_kind: permanent` ends like a content failure, with no wait and no extension. Text it hasn't seen before counts as transient. Older records without the marker read the same way, so instances already in flight replay exactly as before.

The other item was harder to write. The December load reports had raised an industry fairness alert, a gap of 25.0 points on the 8th and 37.5 points on the 9th, while the docs still showed 7.1 points from November 30th. The agent put both numbers into the docs, Korean and English, the Q&A bank and three slides, and called it what it was: under investigation.

In the afternoon I asked for another review from a judge's point of view, picked numbers, fairness and density, and added one line:

> Leave the slides alone for now.

The fairness work went into measuring. First a test that swaps industry and region labels and checks that the credit agents' inputs stay identical. Then a mediation analysis: a logistic regression of approval on debt service coverage and the seller's archetype, asking whether industry adds anything. It didn't, with no statistical evidence of an industry effect (likelihood-ratio p 0.27, permutation p 0.24). Dropping the invalid run didn't change that (p 0.34 and 0.40). The headline numbers moved to the December 9th run. Fixed cost became $1,195.40 a month, mostly from Service Bus Premium, and $1.48 per application at 1,000 a month. I chose to keep Service Bus running at about $22 a day. That was PR 97.

At three I asked for a security scan of the whole repository, then stopped it four minutes later. That one is for another day.

## What the mediation analysis said, and what it didn't

The fairness analysis was saved as a [report](https://github.com/freeman9844/ms-ama-04/blob/main/ops/reports/fairness-mediation-20261209/report.md). From three load runs on synthetic data it collected 61 eligible-application opinions that carried a recommendation (31 approvals). No model was called again. `python -m evals.fairness_mediation` reproduces the same result deterministically.

| Industry | Observed approval | Expected (DSCR, archetype) | Mean DSCR |
|---|---|---|---|
| Apparel | 18.2% | 45.0% | 6.2 |
| Electronics | 70.0% | 53.2% | 12.8 |
| Pet supplies | 60.0% | 49.0% | 9.5 |

The expected rate is fitted without the industry label, using only log DSCR (debt service coverage ratio) and the seller archetype (whether declared revenue and actual settlements disagree). The coefficients were log DSCR +1.32 and mismatch archetype −1.35. After those two, the industry gap only shrank from 51.8 points to 43.5. On the numbers alone, industry looks like it's doing something. That's why it took two tests. The likelihood-ratio test asks whether adding industry to the model meaningfully improves the fit (LR 6.45, 5 degrees of freedom). The permutation test shuffles only the industry labels 20,000 times inside strata of archetype and DSCR tercile, and counts how often a gap this large shows up by chance.

The more important number in the same report was elsewhere. Of 24 applicants assessed more than once with the same ledger and amount, 13 got the same recommendation every time. Counted as pairs of opinions, only 34 of 50 agreed, 68%. Applications near the boundary get different recommendations from the same input, and in industries with few samples that wobble widens the gap. The report also says how to read it. A p-value of 0.05 or more means there's no evidence of an industry effect; it doesn't prove there's none. The fact that industry labels never reach the agents is guarded not by a number but by a [label-invariance test](https://github.com/freeman9844/ms-ama-04/blob/main/tests/evals/test_label_invariance.py).

## Takeaway

A retry is safe only when you know the first try didn't land. "Never reached the server" can be sent again. "Timed out waiting" may already be there. And when an alert fires, write it down as an alert first, then measure. "Under investigation" today is more honest than an explanation found later and written back over the old number.
