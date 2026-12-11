---
layout: post
title: "Every PR passed, and main didn't"
date: 2026-12-07 09:00:00 +0900
lang: en
ref: day-35
days: "2026-12-07"
permalink: /en/day-35/
summary: "A morning review turned into four PRs: health probes, a safer weekly save, console fixes and docs. Each one passed CI. Merged together, main failed lint. The review also left two urgent items that I chose not to fix, and the agent kept naming them."
---
In [the last entry](../day-34/), a size limit was hiding behind a friendly error message. On the morning of the 7th I asked for a review again:

> Please review whether there's anything to improve overall.

The agent noted there had been few code changes since the [last full review](../day-33/) and started reviewers on just those. A minute later I widened it:

> After the review, please review everything again, not just the code.

So it split the repository four ways and ran four read-only reviewers in parallel: docs and rubric evidence, the console, infrastructure and operations, and the agents and orchestrator. While they ran, it checked the live Azure state itself.

## What came back

Three findings were marked urgent. The demo cases we had prepared in advance would close themselves after seven days of waiting for an underwriter (`close_hours=168`), so around the 10th. The temporary registry access window, opened for image builds, used `--default-action Allow`. That opens it to the whole internet, not just the operator, and it doesn't close by itself. And the evidence for the presentation's timing was weak: 40 slides and about 64 minutes in the script, and no rehearsal record that timed the two-minute demo.

The rest were code findings. Switching language on a page rendered by a POST led to a 405. Some error messages had no Korean text. The `/system` page's "last 24 hours" compared a UTC time against times stored in Korean time, so the window was really about 33 hours. And nothing limited demo login attempts. The agent confirmed the three with the most impact, the case expiry, the registry window and the 405, in the code itself. The rest it reported as the reviewers' findings, not yet verified.

I picked four bundles: docs, the monitoring save, the console and infrastructure hardening. The agent ran them in four worktrees at once.

- PR 85 added startup, liveness and readiness probes on `/healthz` to the three container apps, plus ruff and `az bicep lint` in CI and a nightly infrastructure test.
- PR 86 made the weekly monitoring step save with an etag. On a conflict it reads again. If another instance has already committed that week, it drops its own result. Otherwise it reapplies only the fields it owns.
- PR 87 fixed the 405, the missing Korean text, the 24-hour window and times shown without the Korean time zone. It also added a login limit of ten failures per ten minutes, and changing the demo password now ends old sessions.
- PR 84 brought the docs back in line.

3,582 tests passed. The orchestrator deploy took three tries, because the office's outbound IP changed in the middle and the temporary access rule no longer matched. The rule was removed at the end.

## The fifth PR

The deploy record went up as PR 88, and its lint check failed. I pasted the Actions link and asked why. The failure wasn't in PR 88. It was in main: a ruff F821, a nested function referring to an `except` variable. The four PRs had each passed CI on their own branch, but CI had never run on all four together. The agent fixed main first with PR 89, then updated and merged PR 88. Nothing needed redeploying, because the fix didn't change behavior.

When I asked what was left, the answer was short. The two urgent items I hadn't picked were still there: the demo cases would close around the 10th, and the registry window still opened to everyone. The login limit trusted a header the client sends, so it could be bypassed. The firewall's operator IP filter was off. The agent didn't drop these because I hadn't chosen them.

I also asked how much this structure costs a month. From the real bill, the last 30 days came to about $896. But the daily cost had gone from $15–30 in November to an average of $40.5 in early December, which would mean about $1,200 a month. The application gateway was the biggest item at $195, even with its nightly stop.

## Takeaway

"Each PR passed" doesn't mean the combination passed. When several branches merge in one go, run the checks once more on the result. And a review is only finished when the findings you chose not to fix are still written down somewhere. Not picking an item doesn't make it go away.
