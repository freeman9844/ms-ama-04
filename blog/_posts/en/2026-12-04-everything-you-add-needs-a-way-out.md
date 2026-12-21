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

If you're new to it: [Azure SRE Agent](https://learn.microsoft.com/azure/sre-agent/overview) is an operations agent that reads your Azure resources and logs, and when an alert fires it investigates the likely cause before a person does. Think of it as the on-call colleague who looks at the 3 a.m. alert first. [Billing](https://learn.microsoft.com/azure/sre-agent/pricing-billing) is in Azure Agent Units (AAUs) and has two parts: an always-on charge of 4 AAUs per hour for as long as the agent exists, and an active-flow charge for the model tokens it actually spends investigating. As on [the day I asked what a WAF would cost before adding it](../day-11/), I wanted the number before adding anything.

I asked whether I could set it up and stop it. Yes, but stopping it pauses only usage billing. The always-on fee keeps running until the agent is deleted. So the practical option was to keep it as code: create it when needed, delete it after.

> Please set up Azure SRE Agent first. I'll check that the configuration works and then delete it. Make it IaC so it's easy to rebuild later.

## Next to the system, not in it

The agent kept it out of the main deployment. The SRE Agent lives in its own resource group, from a standalone subscription-scope Bicep template, with its own managed identity and its own telemetry. On the main group it gets only Reader and Log Analytics Reader. The settings that templates can't express, such as the incident platform, a sub-agent that investigates alerts, an alert filter and a daily health check, live in a JSON file. Our operations CLI gained three commands: `sre up`, `sre check` and `sre down`. The defaults are read-only permissions, review mode and a monthly usage cap of 500 units, about $50.

The separate group is there so that deletion has one unit. Delete one resource group and the agent, its identity, its log workspace and its Application Insights go together. The template is a [subscription-scope Bicep deployment](https://learn.microsoft.com/azure/azure-resource-manager/bicep/deploy-to-subscription), so even creating the group is in code. Five files:

| File | What it holds |
|---|---|
| [`infra/sre-agent/main.bicep`](https://github.com/freeman9844/ms-ama-04/blob/main/infra/sre-agent/main.bicep) | Subscription scope: the `rg-<env>-sre` group and the module calls |
| `modules/identity.bicep` | A user-assigned managed identity for the agent |
| `modules/agent.bicep` | The agent itself, its own telemetry, connectors to the main logs |
| `modules/target-roles.bicep` | [Reader and Log Analytics Reader](https://learn.microsoft.com/azure/role-based-access-control/built-in-roles) on the main group |
| [`infra/sre-agent/automations.json`](https://github.com/freeman9844/ms-ama-04/blob/main/infra/sre-agent/automations.json) | Incident platform, sub-agent, alert filter, daily check |

The JSON was specific. The sub-agent, `alert-investigator`, is told to read the alert rule and its KQL, query App Insights and Log Analytics for the alert window, compare with recent deployments, and report the most likely cause with evidence, in Korean. It's also told never to change resources. The filter hands Sev0 to Sev2 alerts to that sub-agent, with at most three automated attempts. The daily check is registered as `0 0 * * *`; the portal shows it in UTC, so it runs at 9 a.m. Korean time. The [operations notes](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/operate.md) sum up the usage in three lines:

```powershell
python -m ops sre up                            # Bicep deploy (about 4-8 min), then automations
python -m ops sre check                         # nine checks, exit code 2 on failure
python -m ops sre down --confirm rg-<env>-sre   # remove main-group role assignments, delete group
```

The first `up` hit something the docs hadn't prepared us for. After the incident platform setting changes, the agent stays `InProgress` for a few minutes, and the alert filter is rejected until it finishes. So `up` now waits for `Succeeded` before it continues. The filter also has to name a real sub-agent; there's no default. While it waited, the filter call was refused with `IncidentPlatformConfigurationPending`, and because the error name said exactly what was going on, we didn't wander for long. The order went into code: create the sub-agent first, wait for the platform to reach `Succeeded`, then add the filter. If the platform setting is already the same, `up` skips that change, so it's safe to run again.

`sre check` passed all nine checks: the agent running, both connectors, the two roles on the main group, the sub-agent, the filter and the daily task. The agent said what the checks didn't cover. Nobody had yet seen it investigate a real alert.

Then I opened the portal and saw a banner. The always-on fee is waived until early January 2027. With that, the monthly cost was usage only, capped at $50. I confirmed it worked and decided to keep it for now. That was PR 73, with the waiver end date written into the PR and the operations notes. The [deploy history](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/deploy-history.md) says the waiver ends on January 3, 2027, after which about $292 a month is added, so the decision has to come before then. The decision to keep or delete it has a date.

## The review that found the exit

On the 5th I asked for another full review. The agent ran four read-only reviewers in parallel: one on the changes since the last review, one on the docs, one on the application code, one on the infrastructure and operations code. Running four reviewers at once was the same setup as [the full review on the day this blog began](../day-16/). Most of what came back was small. Two findings were about the thing I'd just added.

`teardown`, the command that removes the whole environment, didn't know the SRE group existed. After a teardown, the agent would keep running alone, and after the waiver it would keep billing.

`sre down` removed the identity's role assignments on the main group through the agent. If `up` had failed before creating the agent, `down` found nothing and left those assignments behind. A role assignment lives on the side that grants access, the main group, so deleting the whole SRE group doesn't take it along. It stays behind as an orphan. And the identity is created and given its roles before the agent, so a failure in the middle produces exactly that state.

Another was about the repository itself. It's public, yet several docs still carried the real resource suffix. Masking had been done once before, but documents keep being written.

The review also found one unrelated bug: a console decision request without its state field was accepted instead of being refused. It now returns 409.

The fixes were short. `teardown` runs `sre down` first when the SRE group exists. The function added to [`src/ops/lifecycle.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/ops/lifecycle.py) is about this size:

```python
def _remove_sre(runner, az, env, sleep) -> None:
    """The SRE Agent group sits outside the main group, isn't deleted with it, and bills always-on."""
    name = env.get("AZURE_ENV_NAME", "").strip()
    if not name:
        return
    group = f"rg-{name}-sre"
    if az(["az", "group", "exists", "-n", group]).strip().lower() == "true":
        sre_agent.down(runner, group, sleep=sleep)
```

`sre down` now looks up the managed identity directly and removes its role assignments even when there's no agent ([`src/ops/sre_agent.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/ops/sre_agent.py)). CI now runs `az bicep build --file infra/sre-agent/main.bicep` next to the main template, because a template that lives on its own can break without anyone noticing unless it's built on its own. Every real suffix became a placeholder, including in the test data. 3,508 tests passed, then PR 74 was merged, deployed and smoke-tested.

## A baseline to come back to

On the 6th I asked the agent to start the application gateway again for testing; it stops itself at night. Then I asked for an operations baseline tag for the day.

The convention was already there. A baseline tag had been made on November 27 as `demo-2026-11-27`, and this one was `demo-2026-12-06`. The container registry is normally reachable only over the private network ([the deploy-window ADR](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-004-private-network-deploy-window.md)), so reading images from the operator's PC takes a short window. The agent opened the temporary registry access window, read the digest of each of the four images, and locked them against overwrite and delete. Then it closed the window, saved a snapshot of the deployment settings outside the repository, and pushed an annotated tag with a release note. The note lists each service's image digest, the Function code commit and the non-secret settings, and masks the suffix. The tag's one-line description says the console image is the one with the PR 74 review fixes, and which version each of the policy, mock API and evaluation images and the Function code is.

Recording digests and [locking images](https://learn.microsoft.com/azure/container-registry/container-registry-image-lock) go together. A tag name can later be moved to another image, but a digest is a hash of the content and never changes. If the image is deleted from the registry, though, the digest is all you have and there's nothing to go back to. So both overwrite and delete were blocked. On the git side it's an [annotated tag](https://git-scm.com/book/en/v2/Git-Basics-Tagging), so the time and description live in the tag itself. If the demo goes wrong in the next few weeks, there's a known-good state with a name.

## Takeaway

Anything you add next to a system needs its own way out, and the cleanup has to learn about it the same day. I built the SRE Agent with care, including its own `down`, and still the main `teardown` would have left it running. "Stop" and "delete" bill differently too. Make the cheap exit the obvious one, and write down the date when a free period ends. And count the traces it leaves in other groups first, role assignments this time. Deleting a group doesn't delete those.
