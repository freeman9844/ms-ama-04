---
layout: post
title: "Rules in WORM, the manual in search"
date: 2026-12-22 09:00:00 +0900
lang: en
ref: day-48
days: "2026-12-22 – 2026-12-23"
permalink: /en/day-48/
summary: "The credit rules moved out of the container images into Blob Storage with a WORM retention policy, with App Configuration holding a hash-checked pointer to the current version, so a new rule version no longer needs a redeploy. Azure AI Search, until then only a required platform resource, got a job: a hybrid search over a per-version policy manual that the officer chat can cite, while the rules still make every decision (ADR-015). A 40-page technical design guide, the decks, the white paper and the cost model were brought up to date with both changes. Last, WAF managed rule sets turned on in the portal were written back into Bicep before the next provision could undo them."
---
[Grading our own deck against the rubric](../day-47/) ended with the gaps filled and technical slides added to the pitch deck. One of those slides carried a line I had read many times without asking about it: "Credit decisions are made not by the LLM but by rules the institution versions." On the morning of the 22nd I finally asked.

> It says "credit decisions are made not by the LLM but by rules the institution versions". Where are the rules stored?

The answer was plain. The rules were YAML files in the repository (`src/policy/rulesets/usd-v2.yaml`, with `usd-v1` next to it), and the policy Dockerfile baked that folder into the image. "Versioned by the institution" really meant Git history and PR review. Changing one threshold meant a PR, an image build and a redeploy.

> What does it mean to split the rules into a dedicated rules service?

> If it has to be done inside Azure, what do you recommend?

The recommendation was Blob Storage with WORM plus App Configuration: keep the Python engine and change only where it reads the rules from, the smallest change on offer.

> Please improve it with the Blob Storage (WORM) + App Configuration combination.

## Moving the rules out of the image

[WORM](https://learn.microsoft.com/azure/storage/blobs/immutable-storage-overview) (write once, read many) storage lets you write a blob but not change or delete it while a retention policy holds. [App Configuration](https://learn.microsoft.com/azure/azure-app-configuration/overview) is a managed key-value store that apps read settings from at run time. The design ([spec](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-22-rules-store-worm-appconfig-design.md)) used each for what it's good at. Published rule files go into a blob container with a [time-based retention policy](https://learn.microsoft.com/azure/storage/blobs/immutable-time-based-retention-policy-overview) of 1,825 days. App Configuration holds only small pointers:

```
policy:ruleset:usd-v2  = {"sha256": "<hex>", "published_at": "<UTC ISO>", "source_image": "<image>"}
policy:current:usd-v1  = {"rules_version": "usd-v2", "sha256": "<hex>"}
```

The policy service rereads the pointer once 60 seconds have passed since the last check, downloads only a version it hasn't seen, and refuses it if the SHA-256 doesn't match the catalog. If the store goes down, it keeps deciding with the last good rules and marks them stale. If it has never read them, it returns 503 and the orchestrator sends the application to an officer. The rules never fall back silently to another version ([`store.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/policy/store.py)).

The heart of the design was who can write. The rules got their own storage account, because worker identities already had write access on the existing data account. Publishing got its own job and its own identity. A first idea, a CLI handing the YAML to the existing ops job, was dropped because starting that job directly through ARM would publish whatever it was given. The new job publishes only the YAML baked into its own image, so the right to change rules is the same as the right to deploy code. Retention stays *unlocked*, so the resource group can still be torn down.

The spec also found something that was already wrong. Copies of rule thresholds lived as constants in code: the console's traffic-light thresholds, the evaluation suite's version and the early-warning floors. The console's copy was still at `usd-v1` values while decisions ran on `usd-v2`. Now each of them follows the `rules_version` written in the decision. That's what the new `monitor_basis` field in the decision carries for the early-warning floors.

#163 merged at 14:51 with 3,186 targeted tests and 203 infra tests passing. The final review caught three bugs before merge: teardown passed an option its command doesn't have, so it would always have stopped there; the runtime image lacked PyYAML, so approving a decision made before the switch would have failed; and an empty `monitor_basis` would have dropped the early-warning basis.

The live switch followed the PR's order (images, provision, `ops rules publish usd-v1` and `usd-v2 --current usd-v1`, `RULES_STORE_ENABLED=true`, provision again). `ops rules status` showed `drift` `[]`. In smoke, the policy service reported its rules source as Azure, and one test application reached `awaiting_officer`. The environment now had 11 private endpoints, 12 DNS zones and 15 managed identities.

## What is AI Search for?

The same afternoon I asked about another box on the architecture diagram.

> The architecture has AI Search. What purpose is it used for?

Nothing in our code called it. It existed because the [standard setup of Foundry Agent Service](https://learn.microsoft.com/azure/ai-foundry/agents/concepts/standard-agent-setup) stores agent data in three customer-owned resources: Cosmos DB for threads, Storage for files and AI Search for vector indexes. We paid for a Basic search service that, in practice, sat empty.

> Please improve it so it's actually used.

The idea was to give the officer chat what it was missing. It already knew each decision's rule text and calculation trace, but when an officer asked why a rule exists or how to check it, the answer was "not in the material". So each rule version got a policy manual. Each rule code has three sections, `Purpose`, `What to verify` and `Common false signals`, with no numbers (thresholds come from the decision trace). Here is one code from the `usd-v2` [manual](https://github.com/freeman9844/ms-ama-04/blob/main/src/policy/manuals/usd-v2.md), shortened:

```
## R108 — Settlement deposits do not reconcile
### What to verify
Review the unmatched settlements, ask where those payouts went and check
for holds, another receiving account or an early-payout arrangement.
```

[ADR-015](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-015-policy-manual-search.md) sets the boundary. The publish job stores the manual in the same WORM container, reads that blob back to check its hash, and indexes it. Before calling the model, the console runs a [hybrid search](https://learn.microsoft.com/azure/search/hybrid-search-overview), keyword (BM25) and vector queries merged into one ranking. It is filtered to the decision's `rules_version` and the codes that actually fired, and it keeps the top 3 passages. They go to both the drafting and the review model as `manual.<code>.<section>` evidence, and `validate_draft` accepts only paths injected in that reply. With no fired codes, there's no search. If search or embedding fails or times out (3 s connect, 5 s read, no retry), the chat answers without the manual and logs `manual_unavailable`.

Foundry's `file_search` would have been the least code, but it was rejected: the model decides whether to search, and the results come back as annotations that `validate_draft` and the independent reviewer can't check. The embedding call goes straight to Foundry, not through APIM. That's an exception to the AI gateway decision, written down in the ADR.

#165 merged at 23:25 after two console infra tests in CI got updated expectations (3,141 targeted tests passed locally).

## Asking about R108 live

The deploy ran the next morning. Console and eval images went out at 07:33 and 07:36, and the provision took 5 min 26 s: the `text-embedding-3-small` deployment, Search roles and the new environment variables. Then `ops rules manual usd-v1` indexed 42 documents and `ops rules manual usd-v2` 63. `ops rules status` showed `drift` `[]`, document counts as expected and index hashes matching the blobs.

The real check was a question. I picked an application that had fired R107, R108 and R112 and asked "What should I verify for R108?" The answer cited `manual.R108.verify` and `manual.R108.purpose`, and App Insights logged a `manual_retrieval` event for three R108 passages in 562 ms. An application with no fired codes didn't search and cited only the rule list, as designed. The record went in as #166 at 08:22 ([deploy history](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/deploy-history.md)), and the App Gateway was stopped again afterwards.

What wasn't measured stays in the open. Evaluation uses a deterministic retriever that reads the manual from the repository, so it measures citation behavior, not hybrid search quality, and smoke doesn't check Search.

## A 40-page guide pinned to one commit

On the evening of the 22nd, in a separate session, I had asked for a Word document in the format of a technical design guide from another project, written from this repository.

> Please review and improve it.

> Please write one more, an English version.

The first draft was 37 pages. The review found a wrong first-deploy order and a wrong description of the ACR network exposure, and added a PowerShell exercise against the policy API that was run locally to check it. Version 1.1 came to 40 pages in each language, with 81 tables, 12 figures and 91 sources pinned to a commit.

> Check the PR for conflicts and merge it.

#164 had no conflicts, since it only added two new files, and merged at 09:12. But its PR body said it was pinned to the commit before #163. By the time it merged, it was two features behind: the rules store and the manual search.

## Catching the documents up

> Please update the decks, the whitepaper and the documents with the latest changes too.

#167 merged at 10:05. White paper v1.6 (ko/en) added the rules store and the manual search, the old 40-slide deck's script grew to about 85 minutes, and the v6 diagram was redrawn with 11 private endpoints, 15 identities, a rules store and the search path. The guide became v1.2 with new sections 8.7 (rules store) and 10.6 (manual search), though its fixed table-of-contents page numbers weren't checked on screen. The deploy history had no entry at all for the 22nd's rules switch. That gap was filled, and the 23rd's end state was corrected to "App Gateway stopped". `tests/docs`: 324 passed.

One gap was reported back: the cost model had no rows for the two new pieces.

> Go ahead.

#168 merged at 10:50 ([cost model](https://github.com/freeman9844/ms-ama-04/blob/main/docs/cost-model.md)). App Configuration Developer costs $0.12 a day (Retail Prices API, Korea Central), about $3.6 a month, with 3,000 requests a day included. The spec had estimated 4,300 to 5,800 requests a day, assuming 3 to 4 replicas checking every 60 seconds. The cost model counted the actual setup instead: the policy app's single replica, whose health probe reads the rules, makes at most about 1,440 reads a day, and adding the console gives at most about 2,880, inside the included amount. Embeddings cost $0.02 per million tokens, so a full reindex of the manuals costs under $0.001. All of these are calculations, and neither item is in the measured fixed cost of $1,206.97, whose window predates them. The formal re-measurement waits until after the 27th.

## The WAF rules I turned on in the portal

In the afternoon I reported something I had done by hand.

> In the WAF's managed rulesets, I enabled MS Bot Manager ruleset 1.1 and MS HTTP DDoS Ruleset 1.0.

A WAF policy on Application Gateway runs managed rule sets. The Default Rule Set (DRS) covers OWASP-style attacks like SQL injection. [Bot Manager](https://learn.microsoft.com/azure/web-application-firewall/ag/bot-protection-overview) classifies bots using Microsoft threat intelligence. The HTTP DDoS rule set (Preview) learns normal traffic and limits sudden floods. Checking the live policy showed one more change: along with the portal change, DRS had moved from 2.1 to 2.2.

Bicep still had DRS 2.1 only, so the next provision would have quietly reverted all of it. Worse, our three body exclusions for chat and translation (`question`, `history.`, `texts`) pointed at DRS 2.1 rules, so under 2.2 they did nothing. They hadn't caused false positives yet only because in [DRS 2.2](https://learn.microsoft.com/azure/web-application-firewall/ag/application-gateway-crs-rulegroups-rules) rule 942430 is paranoia level 2 and off by default.

#169 merged at 15:05. [`appgw.bicep`](https://github.com/freeman9844/ms-ama-04/blob/main/infra/modules/appgw.bicep) now declares all three rule sets, and the exclusions moved to DRS 2.2's 942430 and its replacement rule 99031005, with the same values put on the live policy (`Succeeded`). [ADR-011](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-011-appgw-waf-entry.md) got an amendment with the risk. HTTP DDoS acts only after 24 hours of learning, and we stop the gateway between demos, so it may never learn enough. In Preview it can't exempt an IP, so a burst during a demo could block the operator for 15 minutes. The gateway was `Stopped`, so the traffic check was left for the next smoke run, in `AGWFirewallLogs`.

## Takeaway

Keep what decides apart from what explains, and give each the store it needs. The rules decide, so they live where they can't change, with a hash tying the pointer to the content, and they fail closed. The manual only explains, so it can live in a search index that may be down. When it is, the chat answers without it and the decision stays the same. And a change only counts once the source of truth knows about it. The portal toggle would have been undone by the next provision. The guide was pinned to a commit two features old the moment it merged. The deploy history had no entry for the day the rules moved. Each was caught because someone compared the live state with what was written down.
