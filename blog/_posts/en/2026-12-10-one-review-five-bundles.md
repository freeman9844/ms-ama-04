---
layout: post
title: "One review, five bundles"
date: 2026-12-10 09:00:00 +0900
lang: en
ref: day-38
days: "2026-12-10"
permalink: /en/day-38/
summary: "A whole-repository review came back in four bundles, and I took them all. By evening five PRs were merged: a money bug, docs, the supply chain, cleanup and observability. Twice the agent went against its own spec, and once the final review caught a fix that would have silenced the alerts."
---
In [the last entry](../day-37/), the fairness alert was written down as it was first, and measured after. On the morning of the 10th I asked for another look at everything, with one exclusion:

> /superpowers:brainstorming Please check the whole repository and analyze whether there's anything to improve (please exclude work like the demo, since that will be done later)

Then, so it wouldn't turn into a score review again:

> This is again a job of checking things overall and finding improvements.

As in [the review on the day main failed lint](../day-35/), the agent sent out four read-only reviewers again: code and tests, infrastructure and CI, the rubric, and the docs. It grouped what came back into bundles: A for code correctness, B for docs consistency, C for hardening and D for a paid re-measurement. It recommended A and B. I took all four. Each bundle went the same way: a short design, a plan, the work, a PR, and a question before every merge.

## A and B: money and words

The worst finding in A was about money. The normal approval path already capped the amount at what the seller asked for, `min(requested, …)`. The exception-approval path allowed up to the product maximum, $10,000. So an exception could approve more than was requested. The fix capped it, and then the final review raised the same point as the day before: replay. A journey that started under the old rule must replay under the old rule, so the orchestrator applies the cap only from `journey_version` 3. The console checks every application regardless. A also made consent issuance clean up on every failure path, and made the sweep retry incomplete deletions. 3,681 tests passed, PR 98 was merged and deployed, and the smoke test passed.

B was docs only. One doc listed three consent scopes while the code has four, including marketplace data. The thought-leadership piece was published as v1.3 but listed as v1.2. Two different sets of "three runs" were explained without saying which runs. The Korean and English versions had drifted apart. PR 99 named each run by its ID and brought the two languages back together.

## C: three PRs, two departures from the spec

C split three ways, done in the order C1, C3, C2.

C1 was the supply chain. Seven GitHub Actions were pinned to commit SHAs and the base images to digests, with tests that fail if a new unpinned one appears. Dependabot opens weekly update PRs for pip, Docker and Actions. A new workflow builds the five images and scans them with Trivy, failing only on CRITICAL or HIGH issues that have a fix. All five passed on the first scan. The plan noted that earlier this year tags of the Trivy action itself had been moved to malicious commits, so it pinned a release by SHA instead of trusting a tag. The reviewer called one gap Minor: the pin check didn't read `.yaml` workflow files. The agent raised it to Important, because that gap would let the check skip files silently, and fixed it. PR 100.

C3 was cleanup, and here the agent went against the spec. The spec said to add connection retries to the evaluation harness. But evaluation already calls the same function as production, which retries. A second layer would have made evaluation differ from production, not match it. So the code stayed as it was, and a test now pins the single layer. Tests that relied on `sleep` became event waits. Two price loaders became one, and the pilot's cost unit moved from KRW to USD. PR 103.

C2 changed the live infrastructure, so the agent kept it to additions. Service Bus and Foundry diagnostics went to Log Analytics, with a daily cap of 2 GB. Over the last 31 days the average was 0.36 GB a day and the maximum 0.92. Before the deploy it ran what-if on both the branch and main. Only two creates and one modify were new, and there were no deletes. The 128 noisy modifies showed up on main too. Then the final review found a real problem. When the cap is hit, ingestion stops, and the four existing alerts and the console's charts would just go quiet. So a cap-reached alert was added. PR 104.

The smoke test after C2 failed once, on consent deletion. The agent said it was a bug in the app, not in C2. That one took the rest of the day, and it's the next post. Bundle D, the paid re-measurement, waited.

## Takeaway

A spec is a guess made before you read the code. When the code says otherwise, as when "add a retry" would have meant two retries, the right move is to say so and pin the real behavior with a test. And for any limit you add, ask what happens on the day it's reached. A cap that keeps costs down can also switch off the alerts that would tell you it was reached.
