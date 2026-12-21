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
The fairness alert in [the last entry](../day-37/) was recorded as-is first and measured afterward. On the morning of the 10th I asked for another look at everything, with one exclusion:

> /superpowers:brainstorming Please check the whole repository and analyze whether there's anything to improve (please exclude work like the demo, since that will be done later)

Then, so it wouldn't turn into a score review again:

> This is again a job of checking things overall and finding improvements.

As in [the review on the day main failed lint](../day-35/), the agent sent out four read-only reviewers again: code and tests, infrastructure and CI, the rubric, and the docs. It grouped what came back into bundles: A for code correctness, B for docs consistency, C for hardening and D for a paid re-measurement. It recommended A and B. I took all four. Each bundle went the same way: a short design, a plan, the work, a PR, and a question before every merge.

## A and B: money and words

The worst finding in A was about money. The normal approval path already capped the amount at what the seller asked for, `min(requested, …)`. The exception-approval path allowed up to the product maximum, $10,000. So an exception could approve more than was requested. The fix capped it, and then the final review raised the same point as the day before: replay. A journey that started under the old rule must replay under the old rule, so the orchestrator applies the cap only from `journey_version` 3. The console checks every application regardless. A also made consent issuance clean up on every failure path, and made the sweep retry incomplete deletions. 3,681 tests passed, PR 98 was merged and deployed, and the smoke test passed.

The [design doc](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-10-correctness-fixes-design.md) covered four items briefly. If an exception approval exceeds the requested amount, the officer's decision is rejected with `amount_exceeds_request`. Whether consent issuance fails on a product mismatch, a source-storage failure or a queue send failure, the consent is voided and whatever was half-built is collected. The `consent.granted` event is emitted only after lifecycle scheduling succeeds, so an activity retry can't leave an orphaned consent or a duplicate event. The sweep now also picks up consents that ended without ever writing source data and retries their deletion, stopping at 20 tries and handing over to a person. Finally, writes after a replay starts no longer overwrite the whole document; they use ETag-conditional updates, so fields changed elsewhere in the meantime aren't wiped.

B was docs only. One doc listed three consent scopes while the code has four, including marketplace data. The thought-leadership piece was published as v1.3 but listed as v1.2. Two different sets of "three runs" were explained without saying which runs. The Korean and English versions had drifted apart. PR 99 named each run by its ID and brought the two languages back together.

## C: three PRs, two departures from the spec

C split three ways, done in the order C1, C3, C2. The [C design doc](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-10-hardening-c-design.md) compared three scopes: C1 and C3 only; C1 and C3 plus the additive parts of C2; and all of that plus deleting the unused `gpt-5.4-mini` deployment. It took the second, because a deletion can't be undone. It also listed what it wouldn't do. Parallel tests (pytest-xdist) weren't urgent with the full suite at 6.5 minutes. Running what-if in CI would have meant putting Azure credentials in GitHub, so that was out. Function App diagnostics already went to Application Insights.

C1 was the supply chain. Seven GitHub Actions were pinned to commit SHAs and the base images to digests, with tests that fail if a new unpinned one appears. Dependabot opens weekly update PRs for pip, Docker and Actions. A new workflow builds the five images and scans them with Trivy, failing only on CRITICAL or HIGH issues that have a fix. All five passed on the first scan. The plan noted that earlier this year tags of the Trivy action itself had been moved to malicious commits, so it pinned a release by SHA instead of trusting a tag. The reviewer called one gap Minor: the pin check didn't read `.yaml` workflow files. The agent raised it to Important, because that gap would let the check skip files silently, and fixed it. PR 100.

GitHub's [Actions security hardening guide](https://docs.github.com/actions/security-for-github-actions/security-guides/security-hardening-for-github-actions) gives the same reason for pinning by SHA instead of tag. A tag can be moved to another commit by the repository owner at any time; a full-length commit SHA can't. The trade-off is that a pinned version never moves on its own, so someone has to bump it. That job went to Dependabot. The config looks the same for each ecosystem:

```yaml
- package-ecosystem: pip
  directories: [/, /src/orchestrator]
  schedule:
    interval: weekly
    day: monday
    timezone: Asia/Seoul
  groups:
    pip:
      patterns: ["*"]
  open-pull-requests-limit: 5
```

`groups` folds each ecosystem's updates into one PR, so Monday doesn't bring a flood. Docker watches the five image directories and Actions watches the repository root. The options are in the [Dependabot configuration reference](https://docs.github.com/code-security/dependabot/dependabot-version-updates/configuration-options-for-the-dependabot.yml-file). If a directory goes missing from the list, the [supply-chain test](https://github.com/freeman9844/ms-ama-04/blob/main/tests/ci/test_supply_chain.py) fails. All five base images are the Azure Linux Python 3.12 image, pinned with a digest after the tag. Trivy was told to ignore vulnerabilities that don't have a fix yet (`ignore-unfixed`). A build that blocks on problems nobody can fix ends with people switching the scan off.

C3 was cleanup, and here the agent went against the spec. The spec said to add connection retries to the evaluation harness. But evaluation already calls the same function as production, which retries. A second layer would have made evaluation differ from production, not match it. So the code stayed as it was, and a test now pins the single layer. Tests that relied on `sleep` became event waits. Two price loaders became one, and the pilot's cost unit moved from KRW to USD. PR 103.

C2 changed the live infrastructure, so the agent kept it to additions. Service Bus and Foundry diagnostics went to Log Analytics, with a daily cap of 2 GB. Over the last 31 days the average was 0.36 GB a day and the maximum 0.92. Before the deploy it ran what-if on both the branch and main. Only two creates and one modify were new, and there were no deletes. The 128 noisy modifies showed up on main too. Then the final review found a real problem. When the cap is hit, ingestion stops, and the four existing alerts and the console's charts would just go quiet. So a cap-reached alert was added. PR 104.

## Looking ahead to the day the cap is hit

Here is C2 in a bit more detail. A [diagnostic setting](https://learn.microsoft.com/azure/azure-monitor/essentials/diagnostic-settings) is a per-resource setting that says where its platform logs and metrics go. Service Bus sends all logs (`allLogs`) and metrics, and the Foundry account sends audit logs (`audit`) and metrics, to Log Analytics. Foundry logs land in the `AzureDiagnostics` table. The daily cap is one line of Bicep, `workspaceCapping.dailyQuotaGb` changed from unlimited (-1) to 2. That's more than twice the recent maximum of 0.92 GB. Usage per table came from this query:

```kusto
Usage
| where TimeGenerated > ago(1d)
| summarize GB = sum(Quantity) / 1000 by DataType
| order by GB desc
```

According to the [daily cap docs](https://learn.microsoft.com/azure/azure-monitor/logs/daily-cap), once the cap is reached most data isn't collected until the next reset time. Alerts that run log queries, rather than metrics, have nothing to look at, so they don't fire. It doesn't look like an outage. It looks like a quiet day. So the new alert watches for the stop itself. Every 15 minutes it looks for `OverQuota` in the ingestion category of the workspace's `_LogOperation` records, and raises a severity 2 alert. The Bicep is in the [ops-insights module](https://github.com/freeman9844/ms-ama-04/blob/main/infra/modules/ops-insights.bicep).

```kusto
_LogOperation
| where Category =~ "Ingestion"
| where Detail contains "OverQuota"
```

The 128 noisy modifies in what-if had a reason too. [What-if](https://learn.microsoft.com/azure/azure-resource-manager/bicep/deploy-what-if) compares the template with the current resource state, and it reports read-only properties, `reference()` values computed before deployment, and differences in array order as modifies. So the branch's output alone doesn't tell you what's new. The same command ran against main and only the difference between the two was read; that difference was two creates and one modify. Provisioning ran twice and took 5 minutes 3 seconds and 5 minutes 46 seconds.

The smoke test after C2 failed once, on consent deletion. The agent said it was a bug in the app, not in C2. That one took the rest of the day, and it's the next post. Bundle D, the paid re-measurement, waited.

## Takeaway

A spec is a guess made before you read the code. When the code says otherwise, as when "add a retry" would have meant two retries, the right move is to say so and pin the real behavior with a test. And for any limit you add, ask what happens on the day it's reached. A cap that keeps costs down can also switch off the alerts that would tell you it was reached.
