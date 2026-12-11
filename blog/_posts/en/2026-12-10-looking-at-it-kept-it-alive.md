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

## Three fixes, three new problems

PR 105 wrote it. Each attempt now records when it started and stopped. On deletion, the code reads the project's container list and releases the fence only when no unknown live container was created after the attempt started (minus five minutes). Otherwise it waits. A code review added a 30-minute grace, because a server can keep working after the client gives up.

After the deploy, the stuck consent had already used all 20 deletion retries, and a fence from a dead worker only became eligible after two hours, while the retries ran out in about 95 minutes. The agent could have opened the database to the operator's IP and reset the counter by hand. It proposed code instead, and I agreed. PR 106 cut the threshold to one hour and lets a consent whose only blocker is the fence keep reconciling even after its retries are spent.

It still didn't release. The log said `live_containers count=16`. Those 16 were containers from two smoke runs. The list API showed them as `running` long past their expiry, while asking about each one directly said `expired`. And because this was an old fence without start times, it scanned the whole project, about 7,300 containers, so each sweep took about four and a half minutes.

PR 107 rechecked every container the list still showed as live with a direct request, and counted it as gone only on a 404 or `expired`. Old fences now start from the consent's grant time. The stuck consent was released, and a sweep dropped from about 140 seconds to 19 and then 2.2.

Then the next one got stuck. The first smoke run after that deploy hit another transient 500 and left a fresh fence, and 30 minutes later it still hadn't been released. A direct request for a container, the OpenAI docs say, refreshes its last-active time. The sweep ran every five minutes and asked about a container that hadn't expired yet, which pushed its expiry five minutes further each time. It would never expire as long as we kept checking.

## Stop asking: write it down first

The agent laid out three options: a small fix that only asks about containers the list already shows as past expiry, a redesign, or the small fix now and the redesign after it. I chose the third. PR 108 shipped the small fix, and by that night both stuck consents had finished deleting.

For the redesign the agent wanted a short spike first and said it wouldn't need the deployment window. That was wrong. Foundry's public access was closed, every call got a 403, and nothing was created. It said so and asked again. With the window open, the spike showed that a container created in advance and passed in is the one the run actually uses, both on a direct model call and through our gateway.

The design follows from that. Like [asking for consent at application instead of during an alert](../day-31/), it moves to the front the targets that were meant to be found later by reconciling against the inventory: they are created and recorded first. Before any consent data is sent, the code creates the conversation and the Code Interpreter container and records both on the consent. Only then does it call the model, with that container passed in through `structured_inputs`. When the attempt ends, success or failure, the fence is released, because every target is already known. The inventory reconciliation code was deleted. The transaction-classifier helper records its conversation the same way.

It ran as six tasks with a review after each. The final review found one Important issue, in the manual release procedure for old fences. 3,732 tests passed. That was PR 109.

The deploy plan had a check: stop if any old-style fences remain. There were 44 consents with 73 fenced runs, all still active. The old code released fences only on deletion, never after a successful assessment, so they had piled up quietly. The agent stopped and asked. I chose to deploy and then clean up. The smoke test passed 30 of 30, and a consent's deletion proof finished in 20 seconds instead of waiting out a 30-minute grace.

The cleanup needed write access to a database reachable only from inside the network, where the jobs' identities can only read. The agent gave the smoke job's identity write access to that one container temporarily, ran the cleanup once with ETag-conditional writes and a recorded reason, then removed the access. It released 44 consents and 73 runs with no errors. A fresh count came back 0. The deploy record went in as PR 110.

The next morning I asked a simple question:

> What has been updated over the past two days?

Sixteen PRs had been merged into main since the 9th. Read in order, they made one line: make credit assessment stable, follow up the whole-repository review, then fix the consent-deletion fence.

## Takeaway

Some checks change what they check. Asking a container whether it had expired kept it from expiring. When a safety rule depends on finding out afterwards what might exist, try to turn it around: create and record the targets first, and then there's nothing left to find. And a "should be 0" check before a deploy is worth having. Ours found 73 runs nobody knew about.
