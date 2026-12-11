---
layout: post
title: "The measurement ran the wrong code"
date: 2026-12-08 09:00:00 +0900
lang: en
ref: day-36
days: "2026-12-08 – 2026-12-09"
permalink: /en/day-36/
summary: "I asked why the credit-assessment step succeeded only 89.5% of the time. Overnight the agent built text-free diagnostics and measured. The first run deployed the old code, measured 59.8% anyway, and still told us something true: the failures were overload, not reviews."
---
In [the last entry](../day-35/), the review kept the items I hadn't picked, and I also asked what the setup costs a month. The 8th started with a review from a judge's point of view:

> /superpowers:brainstorming Please review everything from a judge's point of view.

Most of the findings were about evidence. The main part of the talk ran 47 minutes 41 seconds in the script, and there was no timed rehearsal on record. The human-review sample was still empty. The docs said the monthly cost was $822.74, while the bill said about $900. And the agent-step success rate in the evidence was 89.5%, against an SLO of 99%.

The day went to the presentation first. The agent made an English version of the deck, 40 slides with notes, translated in four parallel parts and then checked against the Korean original. That was PR 90, with 29 fixes to terms and translations. PR 91 rewrote the business case in my words: bank and card data alone aren't enough, so we judge with marketplace seller data, and four limits of the old way became this system's requirements. PR 92 put the dev diary first in the README's document map.

Late in the evening I came back to the numbers:

> In the A5·B7 evidence the agent-step success rate is 89.5% and the SLO is 99%, and the actual monthly cost differs too. Is there a way to improve this?

## Reading the 89.5% first

The agent didn't start with a fix. It first read how the 89.5% was counted. It was counted per attempt. In that run 9 of 48 applications failed review on their first credit assessment, 7 recovered on the second try, and 2 ended as failed. So the first-pass rate was 81% (39 of 48), and 95.8% (46 of 48) reached an underwriter. Then it found a defect. The field meant to hold the failure reason held only the word "The", because the helper that strips sensitive detail kept just the first word. We had a failure rate and no reasons.

The cost gap turned out to be a matter of definition. The doc's fixed cost leaves out model usage, because that's counted per application. $896 on the bill minus $72 for models is about $824, the same number. What the docs did miss were two other things: the SRE Agent, still on at roughly $292 a month, and December's rise to an average of $40.5 a day.

I chose to diagnose, fix and measure again, to correct the cost docs now and cut cost later, a $70 budget with one retry, and an automatic rule for what to fix: any rejection category with a share of 20% or more.

## The run that measured main

Overnight the agent worked task by task with a reviewer after each one. Each review round now records rejection categories and failure codes, never the text. Each attempt is kept in the application document, not overwritten. And the operations report gained a credit-assessment diagnosis section. The cost doc fix became PR 93, the instrumentation PR 94.

The first live run came back at 59.8%. Then the agent noticed it wasn't measuring the new code at all. It had run our operations CLI from the worktree, but the shared virtual environment's editable install pointed at the main checkout's source. The CLI's `ROOT` was main, so it built and deployed main, without the instrumentation. The run was invalid. Like [the measurements that stopped at a budget](../day-25/), whose remaining results looked like a sample but were whatever happened to come first, this number wasn't what it looked like.

It still taught us something. The application logs showed why it failed: 59 model timeouts from overload (424), 11 connect timeouts, and 18 token-limit refusals from the gateway. The failures were infrastructure overload, not reviews rejecting the analysis. 25 of 74 credit assessments succeeded, and 23 applications never reached the queue. AI cost was $6.76.

The deploy notes now say to set `PYTHONPATH` to the worktree source and print `ROOT` before deploying. The second run, with the right code, came back at 100% (96 of 96), p95 2.6 minutes, 48 of 48 passing the first time and reaching an underwriter. Claims and summaries were the most rejected categories in review rounds, at 78.3% and 65.2%, and both were over the rule. AI cost was $12.60, about $0.26 per application.

The agent was careful with the 100%. Three runs had given 89.5, 59.8 and 100. With 48 applications per run, that's a trend, not a guarantee.

## Takeaway

Before you trust a measurement, check which code it measured. A tool that finds its own root through an editable install can quietly deploy another checkout. Still, don't throw the invalid run away until you've read its logs. Ours told us the real enemy was overload, which is where the next fix came from.
