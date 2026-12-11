---
layout: post
title: "A dashboard has to say what it counts"
date: 2026-12-03 09:00:00 +0900
lang: en
ref: day-32
days: "2026-12-03 – 2026-12-04"
permalink: /en/day-32/
summary: "The new system health page said critical while everything looked fine, every arrow said 0.0%, and a week later Foundry showed 2.1% failed. All three numbers were correct. None of them said what it was counting."
---
The 3rd was also the day of [the last entry](../day-31/), when one consent was removed and another added. Separately from that consent work, another session that day built a system health page for the console. It has an overall badge, a flow diagram of the architecture with an arrow per dependency, resource health per node, and the four alerts. It was deployed a little after midnight. Ten minutes later I opened it and asked:

> I looked at the system page and it looks normal, so why is overall critical?

Three minutes after that, a second question:

> And why do all the arrows in the flow say 0.0%, when I tested a lot today? I'm looking at 24 hours. Could you also add Last 7 days?

## Critical, and correct

The agent queried the same sources the page uses. The API gateway runs on a Developer tier, which has no SLA, and Azure had started a platform upgrade on it at 00:03. Resource Health reported it as `Unavailable`, reason "Upgrading", transient, and there had been no gateway traffic since 00:10. The verdict was right.

The page was the problem. The gateway node showed its usual metric, "429 0.0%". A node that's down for an upgrade has no 429s, so the one number on screen looked healthy. The agent recalculated the 24-hour verdict by hand with the same formula: the gateway was the only critical node, and none of the four alerts had fired.

## 0.0%, and also correct

The arrows were failure rates, not traffic. In 24 hours there were 29,669 calls from the application gateway to the console and 631 from the orchestrator to Foundry, and almost none failed. So every arrow said 0.0%, which reads like "nothing happened".

I asked for all three changes: a 7-day period, call counts on the arrows, and health before ratios on the nodes. Each arrow now has two lines, the call count on top and the failure rate below, with the exact count on hover. A node whose health is `Unavailable` or `Degraded` shows that first. That was PR 65, merged and deployed before 1 a.m. By then the upgrade was over and the gateway was `Available` again.

The 7-day badge came up as warn: Foundry 2.1% failed, gateway 429s 5.5%.

## A week of 429s

At noon I came back with the 7-day view:

> Looking at 7 days, the gateway had a fair number of 429 errors and Foundry is at 2.1% failed. Can you analyze this in more detail and suggest improvements? Raising the quota might be an option if needed.

The agent read the logs. The gateway returned 429 for 484 of 8,707 requests, for three different reasons:

- 345 came from our own per-agent token-per-minute limits in the gateway policy, not from Azure quota.
- 111 came from the Decision model deployment itself, which had a capacity of 50. At the peak it got 118 calls in one minute.
- 28 came from the gateway's per-caller rate limit of 120 a minute on the Decision API.

Foundry's 2.1% was 97 failures, and every one was one of those gateway 429s coming back through an agent's model connection. And 91% of all of them fell in an 18-minute window on November 28, a load test that submitted 44 applications at once. On a normal day there were almost none.

Quota wasn't the issue. The subscription had plenty of headroom on every model. Only the deployment capacity and our own limits mattered.

The agent offered five changes and I picked all of them. Then it checked again and walked three back. The token-limit 429s had all happened before an earlier increase, and a 48-application load test afterwards had none. The load test's pacing had already been fixed too. Raising limits again without evidence would only add cost and take shared capacity from the evaluation job. The Decision 429s, though, also appeared on later days, during evaluation. I kept two changes:

- Raise Decision capacity from 50 to 150 in place, and the per-caller limit from 120 to 300.
- Stop counting recovered retries as failures.

The agent warned me about the first. Once before, raising this deployment's capacity in place had shown up in the resource but not in the actual limit. So after deploying it checked: the deployment reported 150 requests and 150,000 tokens a minute. It couldn't read the limit header from a call, because the model only accepts private traffic, and that's written down.

## Counting a retry once

For the second change, the page now treats a 429 as recovered when the same operation retried within 35 seconds, takes it out of the failure count, and shows it separately. On 7 days of data Foundry went from 2.1% to 0.4%. The arrow now reads "0.4% · retried 77", and hovering shows "4,509 calls · 0.4% failed · 77 429s recovered by retry". Twenty requests really did fail. Those are the ones worth looking at.

That was PR 70. Later the same day PR 71 expanded Foundry in the flow diagram into a box with a tile for each of the ten agents. It branched before PR 70, so the two collided in the code that draws the arrows. The agent kept both changes in the merge.

## Takeaway

Every number on that page was correct, and three of them still misled me. A health badge has to show the reason with the verdict. A failure rate needs the volume next to it. A failure count has to decide whether a retry that worked was a failure. And when I offered to raise quota, the logs said no. They showed which limits actually mattered, and that three of the five fixes I'd picked weren't needed any more.
