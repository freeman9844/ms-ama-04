---
layout: post
title: "Looking at it kept it alive"
date: 2026-12-10 09:00:00 +0900
lang: en
ref: day-39
days: "2026-12-10 – 2026-12-11"
permalink: /en/day-39/
summary: "One transient 424 left a consent that could never finish deleting. Three fixes in a row each uncovered the next problem. In the last one, checking whether a container had expired pushed its expiry back. The real fix stopped asking: record every target before sending data."
---
[The last entry](../day-38/) left one smoke failure for the next post. The smoke test after the infrastructure bundle failed in one place: a consent's deletion proof never finished. The agent traced it that evening.

In the smoke run, the analyst agent's first credit-assessment call got a 424, because the model behind the gateway returned a 500. The retry succeeded. But the failed attempt was recorded as incomplete, and that left a *fence* on the consent. A fence, set up for deletion proofs [on the day of the English/USD cutover](../day-21/), says: an agent may have put this consent's data somewhere we don't know about, so deletion can't be called complete yet. The analyst uses Code Interpreter, and a container may have been created before the 424 came back. So keeping the fence was right. The problem was that no code ever released one. The docs said "release only after reconciling against the project's inventory", but that path had never been written.

It's worth pausing on what a container is here. [Code Interpreter](https://learn.microsoft.com/azure/foundry/agents/how-to/tools/code-interpreter) is a tool that lets the model run Python in a sandbox, and that sandbox is the container. Files the model used for its calculations and the results of running code stay inside it. A container expires on its own after a period of inactivity, but until then it's one more place consent data might be. That's why a deletion proof has to account for containers as well as conversations.

## Three fixes, three new problems

PR 105 wrote it. Each attempt now records when it started and stopped. On deletion, the code reads the project's container list and releases the fence only when no unknown live container was created after the attempt started (minus five minutes). Otherwise it waits. A code review added a 30-minute grace, because a server can keep working after the client gives up. Per the [reconciliation design doc](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-10-consent-fence-reconcile-design.md), the list comes from `GET /openai/v1/containers`, and the fence keeps the attempt's `started_at` and `stopped_at`. A fence becomes eligible 30 minutes after its attempt stopped, or two hours after it started. Each reconciliation is written to the consent's `fence_reconciliations`, so you can read later why a fence stayed.

After the deploy, the stuck consent had already used all 20 deletion retries, and a fence from a dead worker only became eligible after two hours, while the retries ran out in about 95 minutes. The agent could have opened the database to the operator's IP and reset the counter by hand. It proposed code instead, and I agreed. PR 106 cut the threshold to one hour and lets a consent whose only blocker is the fence keep reconciling even after its retries are spent.

It still didn't release. The log said `live_containers count=16`. Those 16 were containers from two smoke runs. The list API showed them as `running` long past their expiry, while asking about each one directly said `expired`. And because this was an old fence without start times, it scanned the whole project, about 7,300 containers, so each sweep took about four and a half minutes.

PR 107 rechecked every container the list still showed as live with a direct request, and counted it as gone only on a 404 or `expired`. Old fences now start from the consent's grant time. The stuck consent was released, and a sweep dropped from about 140 seconds to 19 and then 2.2.

Then the next one got stuck. The first smoke run after that deploy hit another transient 500 and left a fresh fence, and 30 minutes later it still hadn't been released. A direct request for a container, the OpenAI docs say, refreshes its last-active time. The sweep ran every five minutes and asked about a container that hadn't expired yet, which pushed its expiry five minutes further each time. It would never expire as long as we kept checking.

## Stop asking: write it down first

The agent laid out three options: a small fix that only asks about containers the list already shows as past expiry, a redesign, or the small fix now and the redesign after it. I chose the third. PR 108 shipped the small fix, and by that night both stuck consents had finished deleting. The small fix rests on two numbers the container reports about itself. It only asks directly about containers past their last-active time (`last_active_at`) plus their expiry setting (`expires_after.minutes`) plus five minutes of slack. Before that point it doesn't ask, so asking no longer delays the expiry.

For the redesign the agent wanted a short spike first and said it wouldn't need the deployment window. That was wrong. Foundry's public access was closed, every call got a 403, and nothing was created. It said so and asked again. With the window open, the spike showed that a container created in advance and passed in is the one the run actually uses, both on a direct model call and through our gateway.

The spike relied on [structured inputs](https://learn.microsoft.com/azure/foundry/agents/how-to/structured-inputs) for Foundry agents: placeholders in the agent definition, with the actual values supplied per request. It's a preview feature, and the docs describe Code Interpreter's `container` value as the ID of a preconfigured container. The spike pointed a test agent's Code Interpreter tool at a `container_id` input and declared that input as a required string. Two calls with a pre-created container ID both came back with `code_interpreter_call.container_id` equal to the ID passed in, so the model hadn't created a container of its own. Calling without the input was rejected with 400 `invalid_payload` ("Required inputs [container_id] not provided"), and nothing was created. A container that had been deleted (`DELETE`) returned 404 when fetched again. All test resources were deleted afterwards.

The design follows from that, in the same direction as [asking for consent at application instead of during an alert](../day-31/): before any consent data is sent, the code creates the conversation and the Code Interpreter container and records both on the consent. Only then does it call the model, with that container passed in through `structured_inputs`. When the attempt ends, success or failure, the fence is released, because every target is already known. The inventory reconciliation code was deleted. The transaction-classifier helper records its conversation the same way.

The call order in the [design doc](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-10-consent-fence-precreated-container-design.md) is:

1. Make sure the agent definition exists.
2. Create the conversation (`POST /openai/v1/conversations`).
3. Create the container (`POST /openai/v1/containers`, expiring 20 minutes after last activity).
4. Record both IDs on the consent document.
5. Only then call `/responses`, passing the same `container_id` on every request.

If the consent has already ended at step 4, nothing is recorded, the run stops, and the empty targets just created are deleted right away. No data has gone in yet, so nothing is lost. When recording and the end of the consent happen at the same moment, Cosmos DB's [ETag-conditional writes](https://learn.microsoft.com/azure/cosmos-db/nosql/database-transactions-optimistic-concurrency) decide the order. Both change the same consent document, so only one wins. If the record lands first, deletion removes those targets; if the end lands first, the record is rejected and no data goes out at all. The scope is every path that sends consent data to Foundry: the analyst and reviewer agents, early warning, collections and the transaction-classifier helper. Officer chat, translation and notices don't send consent source data, so they're out of scope.

It ran as six tasks with a review after each. The final review found one Important issue, in the manual release procedure for old fences. 3,732 tests passed. That was PR 109.

The deploy plan had a check: stop if any old-style fences remain. There were 44 consents with 73 fenced runs, all still active. The old code released fences only on deletion, never after a successful assessment, so they had piled up quietly. The agent stopped and asked. I chose to deploy and then clean up. The smoke test passed 30 of 30, and a consent's deletion proof finished in 20 seconds instead of waiting out a 30-minute grace.

The cleanup needed write access to a database reachable only from inside the network, where the jobs' identities can only read. The agent gave the smoke job's identity write access to that one container temporarily, ran the cleanup once with ETag-conditional writes and a recorded reason, then removed the access. It released 44 consents and 73 runs with no errors. A fresh count came back 0. The deploy record went in as PR 110.

The cleanup didn't erase things without a trace. Each released fence carries the reason `reason: "legacy_manual"`, and the details are in the [deploy history](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/deploy-history.md). Here are the two days of fixes in one table:

| PR | What changed | What it uncovered |
|---|---|---|
| 105 | Release fences by reconciling with the container list | 20 retries ran out before the threshold |
| 106 | One-hour threshold, keep reconciling after retries run out | The list showed expired containers as `running` |
| 107 | Check each one directly; old fences start at grant time | Checking pushed expiry back five minutes |
| 108 | Only check containers past their expiry time | The find-it-later structure itself |
| 109 | Create and record targets first | 44 consents, 73 runs with old fences |

The next morning I asked a simple question:

> What has been updated over the past two days?

Sixteen PRs had been merged into main since the 9th. Read in order, they made one line: make credit assessment stable, follow up the whole-repository review, then fix the consent-deletion fence.

## Takeaway

Some checks change what they check. Asking a container whether it had expired kept it from expiring. When a safety rule depends on finding out afterwards what might exist, try to turn it around: create and record the targets first, and then there's nothing left to find. And a "should be 0" check before a deploy is worth having. Ours found 73 runs nobody knew about.
