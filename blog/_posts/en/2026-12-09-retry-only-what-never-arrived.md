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
In [the last entry](../day-36/), even the invalid run was useful: its logs showed the failures were overload, not reviews. On the morning of the 9th the agent showed me two ways to handle the overload from the night before. One: wait between credit-assessment attempts with a durable timer, so a retry doesn't run straight into the same overload. Two: retry more at the level of a single model call. The second one had a catch, and the agent spelled it out. A request that timed out waiting for a response may already have put its input into the conversation, so sending it again could duplicate it.

> Apply 1 together with the safe parts of 2.

## Two layers, and what each may retry

At the call level, connection errors (`ConnectError`, `ConnectTimeout`) are now retried with backoff, like 429s, and the analyst and reviewer agents get three retries instead of one. A connection error means the request never reached the server, so sending it again is safe. A 424, a read timeout or a 5xx is not retried. The server may already have the input.

At the attempt level, a transient failure (analyst or reviewer unavailable, or the activity itself failing) now waits 60 seconds, then 120, with up to three attempts. A content failure, such as a review that didn't pass, still gets two attempts with no wait. The worst-case extra delay is about 9 minutes, inside the 10-minute p95 SLO.

This only applies to journeys started after the deploy. Durable orchestrations replay their history, and an instance that started under the old rules has to replay the same way. So new instances carry `journey_version` 2, and old ones keep the old behavior. The agent also wrote down the price of this: if we ever roll back, the old code can't read version 2 instances.

The live run came back at 96 of 97, 98.97%. The report table rounded that to 99.0% and marked it as a miss in the same row, which looks like a contradiction, so the report now shows two decimals when rounding would land on the target. The one failure was a content rejection that passed on its second attempt. There was no overload during the run, so the new retry path was proven by tests, not live. The final review also corrected our story. Retries raise the share of applications that reach an underwriter. They can't raise a success rate that's counted per attempt. The docs now say that.

One more change followed: the connect timeout went from 120 seconds to 10. Even after all three connection retries, a call now ends in about 47 seconds. That was PR 95.

## Stop early, and say what the alert says

I asked the agent to fix what was left. PR 96 made permanent errors end after two attempts with no waiting: content blocks, 4xx errors other than 408, 424 and 429, the tool-round limit and schema mismatches. Waiting won't fix any of those.

The other item was harder to write. The December load reports had raised an industry fairness alert, a gap of 25.0 points on the 8th and 37.5 points on the 9th, while the docs still showed 7.1 points from November 30th. The agent put both numbers into the docs, Korean and English, the Q&A bank and three slides, and called it what it was: under investigation.

In the afternoon I asked for another review from a judge's point of view, picked numbers, fairness and density, and added one line:

> Leave the slides alone for now.

The fairness work went into measuring. First a test that swaps industry and region labels and checks that the credit agents' inputs stay identical. Then a mediation analysis: a logistic regression of approval on debt service coverage and the seller's archetype, asking whether industry adds anything. It didn't, with no statistical evidence of an industry effect (likelihood-ratio p 0.27, permutation p 0.24). Dropping the invalid run didn't change that (p 0.34 and 0.40). The headline numbers moved to the December 9th run. Fixed cost became $1,195.40 a month, mostly from Service Bus Premium, and $1.48 per application at 1,000 a month. I chose to keep Service Bus running at about $22 a day. That was PR 97.

At three I asked for a security scan of the whole repository, then stopped it four minutes later. That one is for another day.

## Takeaway

A retry is safe only when you know the first try didn't land. "Never reached the server" can be sent again. "Timed out waiting" may already be there. And when an alert fires, write it down as an alert first, then measure. "Under investigation" today is more honest than an explanation found later and written back over the old number.
