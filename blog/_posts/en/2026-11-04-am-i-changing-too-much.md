---
layout: post
title: "Are we changing too much?"
date: 2026-11-04 09:00:00 +0900
lang: en
ref: day-09
days: "2026-11-04"
permalink: /en/day-09/
summary: "After sending \"go\" again and again since morning, I asked Attempt 7 how big the change had become. The honest answer was 52 committed files and about 22,000 lines, so we went back to connecting a minimal flow first: consent check, existing MVP analysis, underwriting result."
---
In [the last entry](../day-08/) I had five folders running at once, and by the end of it Attempt 7 had a consent-first five-agent design and a plan to build it. This one is about the moment that same folder made me stop and ask how big things had become. After approving work there again and again, I asked for the size of the change: 52 committed files and roughly 22,000 lines. Size alone wasn't a defect. It told me how much I would have to review before I could vouch for the minimum workflow.

## A phased improvement, and a run of "go"

In Attempt 7, the plan was to grow the existing lending MVP into a consent-first, five-agent design, where a Consent Lifecycle step is always called before anything else. The agent was working in an isolated worktree, so the original MVP stayed as it was.

Just after midnight I asked a checking question: "Is the current work an improvement that includes the existing MVP, or a new build that ignores it?" The answer was clear: "a phased improvement built on the existing MVP." The screens, chat, data and deployment would be kept. The new parts were consent, withdrawal and deletion, plus a durable base for running agents. I replied, "Yes, go."

Then came the morning. Between 8:01 a.m. and 12:53 p.m. I sent "go" five times. Each time a short report came back: a commit and what had been added, most of them with a line saying no real Azure changes had been made. There were two approval prompts along the way. First, whether to install x86 emulation in WSL, which changes my system (I approved). Then, when the image build ran into an emulator conflict and Podman limits, whether to allow more system changes. I chose to continue with code only.

The reports covered Fabric provisioning, deployment and publishing CLIs, SQL bootstrap, model budgets, and an image check. Each sounded reasonable on its own. I think that is exactly why I didn't see the total.

## Asking for the size in numbers

At 1:30 p.m. I finally asked:

> "What's the current status? Are we changing too much, by any chance?"

The answer opened with "Yes, that's a fair concern." It said the work had shifted toward deployment and operations safeguards, more than connecting the five agents' actual business flow. Then it gave a table and a number:

- The existing MVP was untouched; the new work sat on a separate branch, not merged.
- Built: the Consent Lifecycle, consent-first processing, auth, storage, retries, withdrawal and deletion, and model call budgets.
- Not built: the other four agents of the new design, integration with the existing MVP, and any real deployment.
- Size: **52 files and about 22,000 added lines, counting committed work only.** About 8,300 lines of application code, 8,400 of tests, and 5,300 of dependency lock files. In its words, quite large to call a small MVP improvement.

It named the cause too: the scope grew because deployment automation and verification were built deep first. Its recommendation was to pause further infrastructure work. First connect a minimal flow, "consent check → existing MVP analysis → show the underwriting result", then add the other agents one at a time.

My reply a minute later was that recommendation, repeated almost word for word. The agent turned it into a scoped approval prompt. Changes would be limited to splitting out the consent step and its tests, with no new database, resources or deployment automation. I didn't approve right away. I asked back: "Does this design include orchestration, from an agent point of view?" I think I was worried that cutting back meant losing the "agentic" part. It said yes. The existing workflow service would be the orchestrator, with plain Python code controlling order, conditions and resume, while the analysis agents still use the LLM and tools. Consent decisions and run order would not be left to the LLM. Distributed execution was deferred.

"Yes, please go ahead." Twenty-three minutes later it was committed: four business-code files changed, no new infrastructure, database or screens.

## A processing error, a rollback question, and missing UI

"So can I test it now?" Not quite: the server had to be restarted with the new code first. The 1,334 offline tests had passed, and a live test with Fabric and Foundry needed separate approval because it could cost money. I asked it to prepare and guide me. In the approval prompt I chose a live test on the existing resources and said I would pause the capacity myself. The agent reminded me that this meant the F2 would keep billing until I told it the test was over.

My first test case, SME-001, showed a processing error. I asked why. The agent found a SQL heartbeat failure (`HEARTBEAT_FAILED`). Consent checks, data lookups and the LLM call had all worked; it stopped before the Spark analysis. The detailed SQL error code wasn't in the logs, so it couldn't yet say whether it was a connection problem or a lock.

I think that's when I wobbled. At 2:40 p.m. I asked:

> "Can I throw away what's being developed and roll back to the previous environment?"

The answer was yes, with steps, and with a catch. The same heartbeat code existed in the old MVP too, so a rollback couldn't guarantee the error would go away.

Three minutes later I noticed something else: "The UI looks different too, doesn't it?" It did. The sidebar, dashboard and style improvements had been *uncommitted* changes in the original folder. The new worktree was built from commits, so it never had them. A git worktree checks out a branch into its own folder from the same repository ([git docs](https://git-scm.com/docs/git-worktree)); because the new folder starts from committed content, edits that were saved but never committed in the original folder don't come along. The agent was direct about it: telling me earlier that it would use the existing UI as it was had been inaccurate, and it apologized.

## A narrow port instead of a rollback, and a named phase in the main attempt

I didn't roll back. Instead I asked whether the old UI improvements could be used on the current branch. The agent drew a tight scope: move 13 UI files (styles, templates, icons, page scripts) and their tests. The original folder would stay as it was, the consent and analysis logic would not change, and the heartbeat error would *not* be fixed in this step. I approved, and it was committed at 3:22 p.m.

Then, at 4:01 p.m.: "Analyze the processing error and catch the bug." Before reproducing it, the agent asked to create a separate synthetic test run and possibly run SME-001 through the real LLM and Spark, keeping old records. I approved. It injected a real SQL connection error once, confirmed the fix recovered with a new connection, and a fresh SME-001 finished its analysis. The final fix retries transient errors up to two times. The original root cause stayed unconfirmed, again because the logs didn't have it.

By evening I asked how this would look on Azure. The answer: keep the existing Fabric and Foundry and move only the web process to Container Apps. There was "no need to re-expand" the paused five-agent infrastructure.

The same day, the main attempt went in the opposite direction, and I was the one adding scope. In the afternoon I asked for a credit officer to be able to approve a policy-declined application after a confirmation popup, and it was deployed within the hour. Between 5:32 and 5:56 p.m. I sent request after request:

- a customer application page
- pausing the post-loan replay
- more charts for the officer
- dropping conditional approval
- richer ops metrics
- a six-month maximum loan
- realistic seller names and data
- a tabbed detail page
- realistic post-loan data

Before any code, the agent said the requests together would change policy rules and message contracts, so it called them "architectural" and grouped them into one phase, P9, with a spec first. For the six-month limit it asked how far to apply it, warning that monthly payments would roughly double. I kept 12 months. Then came a plan of 15 tasks and one whole-branch review over 117 files. Three Important issues were fixed, and by 11:56 p.m. it was merged and deployed with 1,350 tests passing.

## What went into the named phases

Reading the main attempt's day back through its commits and the [deploy history](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/deploy-history.md), every change landed somewhere with a name on it.

Around 1 a.m., the [plan](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/plans/2026-11-03-p8-small-loan-sellers.md) for P8 (small loans for online sellers), designed the night before, was carried out: policy limits, synthetic amounts scaled to one sixth, ten seller industries, 48 load-test applicants, a 5,400-second wait for the measurement job and an $8 budget guard. The deploy record went up at 11 a.m., and the afternoon re-measurement snagged on one thing. In transaction classification, every model filed courier payments under "other operating," when the right answer was supplier. For an online seller with no shop, delivery fees are a main supplier cost, but the category wording assumed a physical store. The 2:24 p.m. fix wasn't code; it was two lines of criteria ([`src/agents/txn_classify.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/agents/txn_classify.py), translated here):

```diff
-    "supplier": "payments to suppliers for raw materials, goods, ingredients, etc.",
+    "supplier": "payments to suppliers for raw materials, goods, ingredients, packaging, etc.; courier and logistics fees",
-    "rent": "shop rent",
+    "rent": "business premises rent: shop, office, warehouse, etc. (monthly rent)",
```

According to the deploy history, the classification eval dropped to two failures after the fix. The same measurement showed a 25.0-point gap in approval recommendations across industries, which raised a fairness alert. The record suggested it could come from how short-history applicants were spread unevenly across industries in the test grid.

The 4:35 p.m. policy override looked like a small feature but had careful edges. An officer (CreditOfficer or CreditManager) can approve an application the policy declined or couldn't evaluate, but only through a browser confirmation, with `policy_override` and a reason, and never above the product maximum. Applications the policy found eligible are still blocked by `amount_exceeds_policy` above the policy limit. It kept the rule that the deterministic policy engine holds the final limits ([ADR-003](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-003-deterministic-policy.md)) and opened only a path for a human exception.

P9's [spec](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-11-04-p9-customer-intake-and-officer-ux-design.md) was written at 5:42 p.m., marked approved two minutes later, amended at 6:01 p.m. with seller data, detail tabs and post-loan forecasts, and followed by a [plan](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/plans/2026-11-04-p9-customer-intake-and-officer-ux.md) at 9:23 p.m. Implementation commits ran from 9:30 to 9:49 p.m.: a 12-month term cap, conditional approval removed, policy rules v2 with a product limit of 10 million won, a customer page `/apply` that collects three consents, pause/resume/stop for the post-loan replay on a restructuring request, a seller data engine with business-day calendars and per-channel settlement, and `projected_shortfall`, a four-week balance forecast. Even the deploy order had a reason written down: deploy the orchestrator *before* the console, because the console sends a new field. In that night's 48-application re-measurement the industry gap fell to 12.5 points, clearing P8's alert, and AI cost per application was $0.0589.

That change was not small either. The difference, I think, was visibility. In the main attempt every addition came back to me as a question and landed in a named phase. In Attempt 7 the scope grew inside a stream of "go" replies, and I saw the total only when I asked.

Other attempts showed the same thing that day. In Attempt 3 I asked, "Is it still in progress?" A test had been stuck on an endless wait, and the agent apologized for noticing late. Less than an hour later I asked again. It admitted it wasn't actually working: its earlier "in progress" had meant the overall plan was unfinished, and it apologized for the impression. In Attempt 6, "Is the whole implementation done?" got a plain "no" and a table of the stages left.

If you're about to try this: "go" is fine for small steps, but every so often, stop and ask for the size of the change in numbers.

## Takeaway

Regularly ask "how big has this change become?" The agent will answer honestly, with numbers, but only if you ask.
