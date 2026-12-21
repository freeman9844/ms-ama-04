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

The page queries live when the console opens it. As the [design spec](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-03-system-health-design.md) lays out, the console calls Log Analytics KQL, the [Resource Health](https://learn.microsoft.com/azure/service-health/resource-health-overview) REST API and Cosmos in parallel and keeps the results in memory for 60 seconds. The console's managed identity gets a single [Monitoring Reader](https://learn.microsoft.com/azure/role-based-access-control/built-in-roles/monitor) role at resource-group scope, which covers both the queries and Resource Health reads. Nodes are judged like this:

| Condition | Node |
|---|---|
| Resource Health `Unavailable` | Critical (red) |
| `Degraded`, or request failure rate over 1% (at least 20 samples) | Warn (orange) |
| `Unknown`, no data | Grey |

The gateway node hit the first row, but its label only showed the ratio used in the second. The reason for the verdict wasn't on screen. The gateway's [tier comparison](https://learn.microsoft.com/azure/api-management/api-management-features) lists Developer as a tier for development and evaluation. An outage like this comes with that choice, and the page should have shown it rather than hidden it.

## 0.0%, and also correct

The arrows were failure rates, not traffic. In 24 hours there were 29,669 calls from the application gateway to the console and 631 from the orchestrator to Foundry, and almost none failed. So every arrow said 0.0%, which reads like "nothing happened".

I asked for all three changes: a 7-day period, call counts on the arrows, and health before ratios on the nodes. Each arrow now has two lines, the call count on top and the failure rate below, with the exact count on hover. A node whose health is `Unavailable` or `Degraded` shows that first. That was PR 65, merged and deployed before 1 a.m. By then the upgrade was over and the gateway was `Available` again.

The 7-day badge came up as warn: Foundry 2.1% failed, gateway 429s 5.5%. The 7-day queries took 3–5 seconds per section. Each section has a 10-second limit, and if it runs over, only that section is drawn grey as "query failed". Large call counts are shortened to `x.xk`, with the exact value on hover.

## A week of 429s

At noon I came back with the 7-day view:

> Looking at 7 days, the gateway had a fair number of 429 errors and Foundry is at 2.1% failed. Can you analyze this in more detail and suggest improvements? Raising the quota might be an option if needed.

The agent read the logs. The gateway returned 429 for 484 of 8,707 requests, for three different reasons:

- 345 came from our own per-agent token-per-minute limits in the gateway policy ([`llm-token-limit`](https://learn.microsoft.com/azure/api-management/llm-token-limit-policy)), not from Azure quota.
- 111 came from the Decision model deployment itself, which had a capacity of 50. At the peak it got 118 calls in one minute.
- 28 came from the gateway's per-caller rate limit of 120 a minute on the Decision API ([`rate-limit-by-key`](https://learn.microsoft.com/azure/api-management/rate-limit-by-key-policy)).

Foundry's 2.1% was 97 failures, and every one was one of those gateway 429s coming back through an agent's model connection. And 91% of all of them fell in an 18-minute window on November 28, a load test that submitted 44 applications at once. On a normal day there were almost none.

Quota wasn't the issue. The subscription had plenty of headroom on every model. Only the deployment capacity and our own limits mattered. [Quota](https://learn.microsoft.com/azure/ai-foundry/openai/how-to/quota) is a ceiling per subscription, region and model that deployments share; what actually throttles requests is the capacity assigned to each deployment. The Decision model's quota was 4,500, and the deployment had only 50 of it. It's a pay-as-you-go deployment, so raising capacity adds no fixed cost.

The agent offered five changes and I picked all of them. Then it checked again and walked three back. The token-limit 429s had all happened before an earlier increase, and a 48-application load test afterwards had none. The load test's pacing had already been fixed too. Raising limits again without evidence would only add cost and take shared capacity from the evaluation job. The Decision 429s, though, also appeared on later days, during evaluation. I kept two changes:

- Raise Decision capacity from 50 to 150 in place, and the per-caller limit from 120 to 300.
- Stop counting recovered retries as failures.

The agent warned me about the first. Once before, raising this deployment's capacity in place had shown up in the resource but not in the actual limit. So after deploying it checked: the deployment reported 150 requests and 150,000 tokens a minute. It couldn't read the limit header from a call, because the model only accepts private traffic, and that's written down.

## Counting a retry once

For the second change, the page now treats a 429 as recovered when the same operation retried within 35 seconds, takes it out of the failure count, and shows it separately. On 7 days of data Foundry went from 2.1% to 0.4%. The arrow now reads "0.4% · retried 77", and hovering shows "4,509 calls · 0.4% failed · 77 429s recovered by retry". Twenty requests really did fail. Those are the ones worth looking at.

The rule lives in one KQL query in [`system_service.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/console/system_service.py). It sorts calls by operation, target and time, and treats a 429 as retried when the next row is the same call within 35 seconds. Thirty-five is the agent runtime's 30-second backoff cap plus a margin. Kusto's [`next()`](https://learn.microsoft.com/kusto/query/next-function) compares each row with the one after it.

```kusto
AppDependencies
| sort by OperationId asc, Name asc, TimeGenerated asc
| extend retried = ResultCode == "429" and isnotempty(OperationId)
    and next(OperationId) == OperationId and next(Name) == Name
    and next(TimeGenerated) - TimeGenerated <= 35s
| summarize total = count(), failed = countif(<failed> and not(retried)), retried = countif(retried) ...
```

`<failed>` is the rule we already had: `Success == false`, except that 4xx codes other than 429 are client errors and don't count as node failures. On the evening of the 3rd, while the page was being built, the console showed 960 of 3,769 requests in 24 hours as failed without that rule, and 0 of 3,790 with it. In this 7-day data, 77 of Foundry's 97 failures had been recovered by the runtime's retries, and the remaining 20 were final failures ending in `GatewayThrottled`. Only calls that failed after using up their retries stayed failures.

The gateway node's 429 rate still includes the recovered ones. From the gateway's side, it did reject the request at that moment. The notes on the page say so too.

That was PR 70. Later the same day PR 71 expanded Foundry in the flow diagram into a box with a tile for each of the ten agents. The tiles sit in four rows (underwriting, post-loan monitoring, console, unused), and clicking one jumps to its row in the agent table below. A console-to-Foundry arrow was added, and the flow diagram and agent table now share one gateway query result per period ([design spec](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-04-system-health-agent-flow-design.md)). It branched before PR 70, so the two collided in the code that draws the arrows. The agent kept both changes in the merge. After the merge 1,211 tests passed, and after deployment the 24-hour page and flow drew 14 arrows with no query failures.

## Takeaway

Every number on that page was correct, and three of them still misled me. A health badge has to show the reason with the verdict. A failure rate needs the volume next to it. A failure count has to decide whether a retry that worked was a failure. And when I offered to raise quota, the logs said no. They showed which limits actually mattered, and that three of the five fixes I'd picked weren't needed any more.
