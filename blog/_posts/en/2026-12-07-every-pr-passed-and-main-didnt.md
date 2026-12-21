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

The registry item needs a word of context. This environment keeps the registry on the private network and opens a [deploy window](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-004-private-network-deploy-window.md) only while images are built. But the command that opened the window turned on public access and also set the [network rules' default action](https://learn.microsoft.com/azure/container-registry/container-registry-access-selected-networks) to `Allow`. There was no rule narrowing the registry to the operator's IP, so with a default of allow it was reachable from anywhere on the internet.

```python
registry = ["az", "acr", "update", "-n", env["ACR_NAME"],
            "--public-network-enabled", "true" if acr else "false",
            "--default-action", "Allow" if acr else "Deny", "-o", "none"]
```

The rest were code findings. Switching language on a page rendered by a POST led to a 405. Some error messages had no Korean text. The `/system` page's "last 24 hours" compared a UTC time against times stored in Korean time, so the window was really about 33 hours. And nothing limited demo login attempts. The agent confirmed the three with the most impact, the case expiry, the registry window and the 405, in the code itself. The rest it reported as the reviewers' findings, not yet verified.

I picked four bundles: docs, the monitoring save, the console and infrastructure hardening. The agent ran them in four worktrees at once.

- PR 85 added startup, liveness and readiness probes on `/healthz` to the three container apps, plus ruff and `az bicep lint` in CI and a nightly infrastructure test.
- PR 86 made the weekly monitoring step save with an etag. On a conflict it reads again. If another instance has already committed that week, it drops its own result. Otherwise it reapplies only the fields it owns.
- PR 87 fixed the 405, the missing Korean text, the 24-hour window and times shown without the Korean time zone. It also added a login limit of ten failures per ten minutes, and changing the demo password now ends old sessions.
- PR 84 brought the docs back in line.

## A closer look at the four PRs

[Health probes](https://learn.microsoft.com/azure/container-apps/health-probes) are how Container Apps keeps asking a container "are you alive?" Startup waits for the first boot, liveness restarts a container that has hung, and readiness keeps traffic away from a replica that isn't ready. The three apps had none until now. These are the values in [`infra/modules/container-app.bicep`](https://github.com/freeman9844/ms-ama-04/blob/main/infra/modules/container-app.bicep):

```bicep
var probes = placeholder || empty(healthPath) ? null : [
  { type: 'Startup',   httpGet: healthGet, initialDelaySeconds: 10, periodSeconds: 10, timeoutSeconds: 5, failureThreshold: 10 }
  { type: 'Liveness',  httpGet: healthGet, initialDelaySeconds: 10, periodSeconds: 30, timeoutSeconds: 5, failureThreshold: 3 }
  { type: 'Readiness', httpGet: healthGet, initialDelaySeconds: 10, periodSeconds: 10, timeoutSeconds: 5, failureThreshold: 3 }
]
```

Startup waits up to about 110 seconds (10 s + 10 s × 10) because OpenTelemetry and SDK initialization make cold starts slow. A placeholder container, before a real image exists, has no `/healthz`, so it gets no probes. Ruff runs with no style rules, only `F` (pyflakes, real bugs) and `E9` (syntax errors), and Bicep got [`az bicep lint`](https://learn.microsoft.com/azure/azure-resource-manager/bicep/linter). The nightly infrastructure test runs at 18:00 UTC, 3 a.m. in Korea.

The etag save follows on from [what the December 3 review caught](../day-31/). That time one field, the switch-off, was protected; this time the whole weekly save is. Weekly processing read the loan document, spent seconds to tens of seconds on an investigation (an LLM call) and outreach, then overwrote the whole document without an etag. A switch-off, a decision or a redelivery of the same week arriving in between could silently vanish. [Optimistic concurrency](https://learn.microsoft.com/azure/cosmos-db/nosql/database-transactions-optimistic-concurrency) in Cosmos DB means "write only if the version I read, the etag, is still current." Now a conflict means read again, put only the fields the weekly step owns onto the fresh document, and retry.

The login limit returns 429 after ten failures per client in ten minutes. The deploy included a five-minute provision, and all three apps came up Healthy with all three probes. It also confirmed that the console's auth layer doesn't block the `/healthz` probe: probes call the replica directly, and auth sits only on the ingress path.

3,582 tests passed. The orchestrator deploy took three tries, because the office's outbound IP changed in the middle and the temporary access rule no longer matched. The rule was removed at the end.

## The fifth PR

The deploy record went up as PR 88, and its lint check failed. I pasted the Actions link and asked why. The failure wasn't in PR 88. It was in main: a ruff F821, a nested function referring to an `except` variable. The four PRs had each passed CI on their own branch, but CI had never run on all four together.

To be precise, it was where two of them met for the first time. PR 85 added the ruff check to CI, and PR 86 added new code to the weekly step. PR 86's branch had no ruff check, and PR 85's branch didn't have that code. Both were green, and the new check read the new code for the first time on the merged main. The rule was [F821, undefined name](https://docs.astral.sh/ruff/rules/undefined-name/). Python [deletes `e` at the end of an `except ... as e` block](https://docs.python.org/3/reference/compound_stmts.html#the-try-statement), so a nested function defined inside the block that reads `e` later may find no such name. The fix was two lines:

```python
    except Exception as exc:  # noqa: BLE001
        e = exc  # a plain local for the nested mark(); the except target is deleted at block end
        outcome = None

        def mark(loan: dict[str, Any]) -> bool | None:
            ...  # reads e
```

GitHub has tools for exactly this, such as a [merge queue](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue) that re-runs checks on the combined result. That day we merged the four one after another within a little over a minute, without one, and main's lint caught the gap. The agent fixed main first with PR 89, then updated and merged PR 88. Nothing needed redeploying, because the fix didn't change behavior.

When I asked what was left, the answer was short. The two urgent items I hadn't picked were still there: the demo cases would close around the 10th, and the registry window still opened to everyone. The login limit trusted a header the client sends, so it could be bypassed. The firewall's operator IP filter was off. The agent didn't drop these because I hadn't chosen them.

I also asked how much this structure costs a month. From the real bill, the last 30 days came to about $896. That's the actual billed amount from [Cost Management's cost analysis](https://learn.microsoft.com/azure/cost-management-billing/costs/quick-acm-cost-analysis), not an estimate from the docs. But the daily cost had gone from $15–30 in November to an average of $40.5 in early December, which would mean about $1,200 a month. The application gateway was the biggest item at $195, even with its nightly stop. It's the same resource that came in on [the day I asked what a WAF would cost first](../day-11/).

## Takeaway

"Each PR passed" doesn't mean the combination passed. When several branches merge in one go, run the checks once more on the result. Especially when one PR changes the checks and another changes the code: the first place they meet is main. And a review is only finished when the findings you chose not to fix are still written down somewhere. Not picking an item doesn't make it go away.
