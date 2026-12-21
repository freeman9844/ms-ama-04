---
layout: post
title: "One loan, start to finish"
date: 2026-12-13 09:00:00 +0900
lang: en
ref: day-41
days: "2026-12-13"
permalink: /en/day-41/
summary: "A Dependabot pip update failed CI on a telemetry version conflict, a hard-coded pin in a test, and a framework major that CI never ran. The follow-up PR fixed all three and held back that major. Then a new $5,000, six-month application went through the live Azure deployment, from intake to officer approval to a 26-week post-loan replay that ended in full repayment."
---
[The last entry](../day-40/) ended with PR 115 open late on the 12th: 32 commits of number checks, a purpose-end retry, new evaluations and module splits. Just after midnight I asked the agent to check it and merge if there were no conflicts. All ten CI checks were green, and it was merged. Merging doesn't deploy anything to Azure. There's no deploy-on-push workflow, so the live app was still on the earlier build.

## A bot's update is a proposal

Two Dependabot PRs were waiting. Dependabot had been set up for weekly updates in [day-38](../day-38/), as part of the supply-chain work, and these were its first: #101 with five GitHub Actions updates, and #102 with eleven pip updates, now conflicting with main. When I said go ahead, the agent merged #101. Tests, image builds and the blog's Pages build all passed. Dependabot closed #102 and opened #116 on top of the new main, and its CI failed.

There were three problems, and only two of them showed up as red checks.

1. A test, `test_console_pins_same_pyyaml_as_policy_api`, hard-coded PyYAML 6.0.3. The console now pinned 6.0.4, so the test failed even though the policy service and the console still matched each other. The test compared each one against a constant instead of against the other.
2. The evals image failed to build. `azure-monitor-opentelemetry` 1.8.12 requires the OpenTelemetry httpx instrumentation below 0.67, and the PR bumped it to 0.67b1. Each line looked fine alone. Together they couldn't be installed.
3. The orchestrator's requirements file moved `azure-functions` from 1.25 to 2.4.0, a major version. `pyproject` still said 1.26, and CI installs from `pyproject`, so no test ever ran the 2.x code. And 2.x requires Python 3.13 or newer.

The third one is the one that worries me. A green build would have shipped a major version CI never tested. I chose to fix it in a follow-up rather than close the bot's PR. PR 117 kept the httpx instrumentation at 0.66b1, set `azure-functions` to 1.26.0 to match `pyproject`, updated the test to 6.0.4, and told Dependabot to ignore major versions of `azure-functions`, so that upgrade comes back as a planned change, not a weekly surprise. It was merged at 14:35, and #116 was closed.

## The three problems, up close

The second problem came from how version strings are read. Under Python's [version specifiers spec](https://packaging.python.org/en/latest/specifications/version-specifiers/), `0.67b1` is beta 1 of 0.67 and sorts after beta 0, `0.67b0`. So a requirement of `<0.67b0` accepts no pre-release of 0.67 at all. Dependabot bumped each package to its latest on its own; it didn't try to satisfy an upper bound another package had set. In the [evals image requirements](https://github.com/freeman9844/ms-ama-04/blob/main/requirements-eval.txt), one line changed:

```text
azure-monitor-opentelemetry==1.8.12
opentelemetry-instrumentation-httpx==0.66b1   # back from 0.67b1
```

The fix for the third problem is four lines on the pip entry in [`dependabot.yml`](https://github.com/freeman9844/ms-ama-04/blob/main/.github/dependabot.yml):

```yaml
ignore:
  # Major bumps of the Functions binding library need a manual review against the Functions runtime.
  - dependency-name: azure-functions
    update-types: ["version-update:semver-major"]
```

`ignore` doesn't drop the package entirely. With `update-types` blocking only major updates, minor and patch updates within 1.x still arrive as PRs. The exact meaning of each option is in the [Dependabot configuration reference](https://docs.github.com/code-security/dependabot/dependabot-version-updates/configuration-options-for-the-dependabot.yml-file). Writing the reason in a comment was deliberate, so that whoever wants to remove the rule months from now knows what to check before removing it.

The verification had gaps, and the agent wrote them down as they were. The eight related tests passed locally. But the pip mirror in my development environment didn't have the new versions yet, so the install check was left to CI. And because CI doesn't build the orchestrator's dependencies separately, it said it hadn't confirmed that the edited file actually installs.

## Running the main scenario for real

Tests had passed all week, but tests don't use the deployed app. So I asked for a live run:

> Please run the tests for the main scenario yourself (loan request, approval, through generating the 26 post-loan weeks) and confirm whether it works.

The agent checked the deployment first. New applications were open, the WAF allowed my current IP, the failure-injection toggle was off and Service Bus was active. But the Application Gateway was stopped, to save money. Starting it takes six to ten minutes and costs money for as long as it runs. I chose to start it, run the test, and stop it again. [Application Gateway](https://learn.microsoft.com/azure/application-gateway/overview) is the layer-7 load balancer in front of the console, and its WAF policy lets only allowed IPs reach the console. With the gateway stopped, the app is still running but there's no door in from outside.

Leaving the prepared demo cases alone, the agent picked a pet-supplies shop from the synthetic seller list and applied for $5,000 over six months through the console at 14:48. Three consents, data collection, metrics. About two minutes later the application was in the officer queue. Taking all three consents at application time follows the decision to [ask for consent at application rather than during an alert](../day-31/). Policy said eligible, the analyst agent recommended full approval, and the review agent passed it in one round. The officer approval took effect at once: approved for $5,000, and monitoring registered at 0 of 26 weeks.

Then the 26-week replay, which simulates the loan's first half year week by week. It finished in about two minutes:

| What | Result |
|---|---|
| Weeks | 26/26 |
| Status | Loan repaid, 6/6 installments |
| Watch | Weeks 10 and 22, order dips |
| Resolved | Weeks 12 and 24 |
| Alerts | 0 |
| Collections | First installment missed, pre-approved reminder sent by the agent, paid on the next debit |

The collections line was the one I wanted to see. The first scheduled debit failed, and the collections agent sent a pre-approved reminder on its own, marked "Sent by agent". The next debit went through. No step showed an error or a fallback. Afterwards the agent stopped the Application Gateway again.

There was a reason that line mattered. [While preparing the live demo](../day-30/), the scene where the collections agent sends a message on its own ended in a fallback on its first live run. The model was fine, but the tool had rejected its proposal with an error that gave it nothing to fix. This time the same path ran all the way through, on a new application rather than a demo case, with nobody touching it. The other rows are worth reading too. Watch is the observation stage just above normal in early warning, with Medium and High above it. It means orders fell below the baseline and are worth watching. Both times it resolved within two weeks and never rose to Medium or above.

That afternoon other workspaces also added English narration and subtitles to the demo videos for reviewers. Then I asked for the blog and the deck to catch up, which is how these two entries were written.

## Takeaway

A dependency bot's PR is a proposal, not a decision. The dangerous part of #116 wasn't the red checks. It was the major version that CI couldn't see, because two files pinned the same package differently. Keep one source for each pin, test the pins against each other rather than against a constant, and hold back majors on purpose. And a green test suite doesn't show that the deployed pieces still fit together. One real loan, from application to repayment, does. If the run needs paid infrastructure, start it for the test and stop it afterwards.
