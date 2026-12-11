---
layout: post
title: "Everything you add needs a way out"
date: 2026-12-04 09:00:00 +0900
lang: en
ref: day-33
days: "2026-12-04 – 2026-12-06"
permalink: /en/day-33/
summary: "I added an Azure SRE Agent next to the system, in its own resource group, as code. It worked, and a free period meant I kept it. The next review found that teardown didn't know it existed, so the cleanup had to grow with the system."
---
In [the last entry](../day-32/), I suggested raising the quota might be an option, and the logs said no. They showed which limits actually mattered. The next question stayed with operations. On the afternoon of the 4th I asked a cost question:

> If I add Azure SRE Agent to the current environment, how much does the cost go up, and is there a real benefit from an operations point of view?

The agent said not to run it permanently yet. It's billed in agent units at $0.10 each. The always-on part alone is 4 units an hour, about $292 a month, roughly 35% of our current fixed cost, and this environment barely raises alerts. Usage on top would be roughly $45 to $240 a month depending on the model and how many incidents it investigates. It was clear these were estimates from public prices, not measurements. Before a real production launch, it said, the case would be different.

I asked whether I could set it up and stop it. Yes, but stopping it pauses only usage billing. The always-on fee keeps running until the agent is deleted. So the practical option was to keep it as code: create it when needed, delete it after.

> Please set up Azure SRE Agent first. I'll check that the configuration works and then delete it. Make it IaC so it's easy to rebuild later.

## Next to the system, not in it

The agent kept it out of the main deployment. The SRE Agent lives in its own resource group, from a standalone subscription-scope Bicep template, with its own managed identity and its own telemetry. On the main group it gets only Reader and Log Analytics Reader. The settings that templates can't express, such as the incident platform, a sub-agent that investigates alerts, an alert filter and a daily health check, live in a JSON file. Our operations CLI gained three commands: `sre up`, `sre check` and `sre down`. The defaults are read-only permissions, review mode and a monthly usage cap of 500 units, about $50.

The first `up` hit something the docs hadn't prepared us for. After the incident platform setting changes, the agent stays `InProgress` for a few minutes, and the alert filter is rejected until it finishes. So `up` now waits for `Succeeded` before it continues. The filter also has to name a real sub-agent; there's no default.

`sre check` passed all nine checks: the agent running, both connectors, the two roles on the main group, the sub-agent, the filter and the daily task. The agent said what the checks didn't cover. Nobody had yet seen it investigate a real alert.

Then I opened the portal and saw a banner. The always-on fee is waived until early January 2027. With that, the monthly cost was usage only, capped at $50. I confirmed it worked and decided to keep it for now. That was PR 73, with the waiver end date written into the PR and the operations notes, so the decision to keep or delete it has a date.

## The review that found the exit

On the 5th I asked for another full review. The agent ran four read-only reviewers in parallel: one on the changes since the last review, one on the docs, one on the application code, one on the infrastructure and operations code. Running four reviewers at once was the same setup as [the full review on the day this blog began](../day-16/). Most of what came back was small. Two findings were about the thing I'd just added.

`teardown`, the command that removes the whole environment, didn't know the SRE group existed. After a teardown, the agent would keep running alone, and after the waiver it would keep billing.

`sre down` removed the identity's role assignments on the main group through the agent. If `up` had failed before creating the agent, `down` found nothing and left those assignments behind.

Another was about the repository itself. It's public, yet several docs still carried the real resource suffix. Masking had been done once before, but documents keep being written.

The review also found one unrelated bug: a console decision request without its state field was accepted instead of being refused. It now returns 409.

The fixes were short. `teardown` runs `sre down` first when the SRE group exists. `sre down` removes the identity's role assignments even when there's no agent. CI now builds the SRE template too. Every real suffix became a placeholder, including in the test data. 3,508 tests passed, then PR 74 was merged, deployed and smoke-tested.

## A baseline to come back to

On the 6th I asked the agent to start the application gateway again for testing; it stops itself at night. Then I asked for an operations baseline tag for the day.

The convention was already there. The agent opened the temporary registry access window, read the digest of each of the four images, and locked them against overwrite and delete. Then it closed the window, saved a snapshot of the deployment settings outside the repository, and pushed an annotated tag with a release note. The note lists each service's image digest, the Function code commit and the non-secret settings, and masks the suffix. If the demo goes wrong in the next few weeks, there's a known-good state with a name.

## Takeaway

Anything you add next to a system needs its own way out, and the cleanup has to learn about it the same day. I built the SRE Agent with care, including its own `down`, and still the main `teardown` would have left it running. "Stop" and "delete" bill differently too. Make the cheap exit the obvious one, and write down the date when a free period ends.
