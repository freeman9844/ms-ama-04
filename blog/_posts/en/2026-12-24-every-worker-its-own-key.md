---
layout: post
title: "Every worker gets only its own key"
date: 2026-12-24 09:00:00 +0900
lang: en
ref: day-49
days: "2026-12-24"
permalink: /en/day-49/
summary: "The per-role worker identities from the earlier identity split still shared one set of data grants, so each worker could write the whole database. PRs #170–#173 gave each of the six identities its own Cosmos DB, Blob, Key Vault and Foundry grants, deleted the old broad assignments that provisioning leaves behind, and added a guard, a conditional deploy and a 403 alert. The rarely used restructure and pause paths were run live under the new permissions, with zero worker 403s. The second half of the day went to the capstone deck, four technical articles, rubric fixes and a per-loan break-even calculator that showed the 60% savings target still loses money."
---
[Last time](../day-48/) the credit rules moved into Blob WORM storage and App Configuration, the policy manual went into AI Search for hybrid search, and the WAF rule sets turned on in the portal were written into Bicep. With that done, I asked for one more review shortly after midnight.

> /superpowers:brainstorming Review and analyze whether there are any further improvements.

The top finding was about permissions, and it was uncomfortable.

## One identity each, one key for all

On [day 46](../day-46/) the shared worker identity was split into six: one per worker role (journey, assemble, assess, consent, monitoring) and one for the one-minute wake job. That split only covered Service Bus. Each identity could touch only its own queues, but the data grants were still identical for all six:

- Cosmos DB: Data Contributor on the whole database
- Storage: Blob Data Contributor on the entire data account
- Key Vault: read access to the pseudonymization key
- Foundry: Foundry User and OpenAI User, plus Data Owner on the sandbox group

So if a prompt injection took over the assess agent or the monitoring worker, the blast radius was the whole database. Six separate identities, but the same master key on every keyring.

The design offered two directions: narrow the grants now (A), or rework the cost numbers first (B). I chose A for all six roles and pushed B until after the 27th. The design also wrote down what we must not end up with: a rarely used path breaking with 403 in the middle of a demo, or docs that say "split" while the old broad grants are still live.

## A matrix built from the code, not the draft

The grants now live in one file, [`infra/worker-data-grants.json`](https://github.com/freeman9844/ms-ama-04/blob/main/infra/worker-data-grants.json). Bicep and the ops tooling both read it. Cosmos DB moved from database scope down to individual containers. Cosmos has its own [data-plane RBAC](https://learn.microsoft.com/azure/cosmos-db/nosql/security/how-to-grant-data-plane-role-based-access), separate from Azure RBAC, and it can be assigned at container scope.

The first draft of the matrix came from the design doc. Checking it against the code's actual reads and writes changed a lot of cells:

| Role | Draft | Code says |
|---|---|---|
| journey | read loans | writes loans; also writes consent commands and deletion proofs |
| assemble | write classifications | doesn't touch classifications; writes deletion proofs |
| monitoring | write applications, Blob read | only reads applications; writes consents; Blob write (it saves flow files) |
| wake | write translations | doesn't need translations |

With the draft, monitoring would have failed the first time it saved a flow file.

One code change was needed. Every journey worker read the pseudonymization key from Key Vault at startup, so a role without the key permission couldn't even start. The key is now read on first use and cached:

```python
def lazy_pseudonym_key(env, credential):
    return cache(lambda: load_pseudonym_key(env, credential))
```

There was a trap here. The step that classifies transactions with an LLM already had a fallback: if anything inside its `try` block failed, it used the rule-based classification. If the key were read inside that block, a Key Vault error would be saved as a normal rule result and never retried. So the key is read outside the `try`, and a key failure fails the step.

## Provisioning doesn't delete

The hardest part wasn't adding the narrow grants. It was getting rid of the broad ones. [Incremental deployment](https://learn.microsoft.com/azure/azure-resource-manager/templates/deployment-modes) leaves resources in place even when they're removed from the template. Cosmos SQL role assignments are named from a hash of the account, principal, role and scope, so the new container-scope assignment gets a different name, and the old database-scope one simply stays.

So #170 added `ops rbac workers status|prune` ([`src/ops/worker_rbac.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/ops/worker_rbac.py)). `status` compares the live assignments with the matrix and reports what's missing and what's extra. `prune` is a dry run by default and only touches the (principal, scope, role) combinations the matrix manages.

The final review before merging caught an ordering problem. If you delete the broad grant before the narrow one exists, the worker gets 403s. So `prune --apply` now refuses to delete anything while `missing` isn't empty, and only `--force` overrides it. All 4,526 tests passed.

## The live rollout

The rollout record is #171. Before deploying, `status` showed `missing 32, extra 13`.

`azd provision` took 21 minutes 29 seconds (about 16 of them on Cosmos role assignments). The workers came up on new revisions and smoke passed while the old grants were still there. At 07:31 `status` showed `missing 0, extra 13`. Only then did `prune --apply` run. It deleted 13 assignments (six Cosmos database-scope grants, Blob for assess, key access for three roles, and three Foundry and sandbox grants for assemble), and `status` showed `missing 0, extra 0`.

Then came the scenarios: smoke (33 items, 0 failures), application to decision for three applications, consent revoke to deletion proof, a grievance, two 26-week replays, and pretranslation. Cosmos containers open lazily, so a missing grant only shows up the first time a path touches that container. Running the rare paths is the only real check.

I counted 403s in the logs for the two hours after the prune:

| Target | Requests | 403s |
|---|---|---|
| Cosmos DB | 7,978 | 0 |
| Key Vault | 31 | 0 (14 × 401 were normal auth challenges) |
| Blob | 103 | 0 |
| Foundry | 1,130 | 2 |

The two Foundry 403s came from Defender for Cloud's AI protection reading indexes, not a worker; they had appeared daily since 12-10, before the prune too. The restructure decision path never started because no plan proposal came up, so I wrote it down as unverified.

## Closing the gaps

Mid-morning I asked again.

> From a senior engineer's point of view, are there further improvements?

The answer became #172, with three items.

**A smaller allowlist.** Assess and monitoring were on the decision API's caller list behind the AI gateway but never called it. Only the journey worker and the evaluation job remain.

**Skip Cosmos assignments that haven't changed.** About 16 minutes of the morning provision went to Cosmos assignments. Cosmos takes an account-wide lock for each one, so all 37 are written one at a time, and every provision wrote them again. Now Bicep hashes the assignment list, and if it matches the hash from the last successful provision, it skips them ([conditional deployment](https://learn.microsoft.com/azure/azure-resource-manager/bicep/conditional-resource-deployment)):

```bicep
var grantsHash = uniqueString(string(sqlRoleAssignments))

resource sqlRa '...sqlRoleAssignments@2024-11-15' = [for a in sqlRoleAssignments: if (grantsHash != appliedGrantsHash) {
  name: guid(cosmos.id, a.principalId, a.roleDefinitionGuid, a.scope)
  ...
}]
```

The check lives in Bicep, so a plain `azd provision` behaves the same way. The weak spot is documented: if someone deletes an assignment by hand, the hash doesn't notice, so you blank it to force a re-apply.

**A 403 alert.** A one-off log query isn't monitoring. `alert-worker-data-403` is a [log search alert](https://learn.microsoft.com/azure/azure-monitor/alerts/alerts-types) that runs every 15 minutes and counts 403s from the six worker identities on Cosmos, Key Vault, Blob writes and deletes, and Foundry. It costs about $0.50 a month. Assess getting a 403 when deleting a Blob is excluded, because the wake job deletes it again by design; an alert that fires on normal behavior gets ignored. Over the past 7 days the query returned 0 rows, and to make sure 0 didn't mean "wrong table", I ran it for 2xx and got rows for all four targets.

## Running the rare paths on purpose

#173 records the live check. The first provision with the hash wrote 37 assignments in 49.85 seconds. The second wrote 0 in 38.77 seconds. That saved only about 11 seconds, because the assignments already existed. The big win only comes when assignments are new, like the 16 minutes in the morning. I wrote down the honest number.

Restructuring hadn't run in the morning, so I made it run. A new $5,000, six-month application was approved at 12:44, the replay stopped at week 14 on a missed third installment, and a collections proposal with hardship was approved. The restructure request came in at 12:50:48 and was approved nine seconds later. Worker 403s: 0.

Next was pause. The `ops pause` from [day 45](../day-45/) deletes the Service Bus Premium namespace between demos, and meanwhile the wake job has to handle consent commands itself with its new narrower grants. During the pause (1,726 seconds) I sent a revoke and an "expire now" from the console. Both returned 202 into the inbox, the wake job processed them without the bus, and both deletion proofs were Complete by 13:37. After `ops resume` (468 seconds) the outbox sent the queued revocation and the application closed by 13:47.

In the 6.4 hours after the prune, the alert query still returned 0 rows. The leftover test application was declined, the App Gateway stopped again, and ACR public access turned off.

Some limits remain. The data storage account is still scoped at the account level, because containers are created per consent, so Blob ABAC was put off. The wake job keeps broad grants, because the maintenance sweep and the pending-outbox work share its identity. The Foundry account is still shared.

## The other half of the day

Meanwhile, in a separate worktree, four technical articles for engineers were in progress. In the afternoon, reading the drafts, I answered:

> It doesn't seem to have much real Azure technical insight. Review the whole project again and think it over. I want to post it on the LinkedIn blog.

That became the article on deleting Foundry resources (polling Code Interpreter containers extended their expiry, so cleanup target IDs are now registered in Cosmos before any data is sent). The others cover token-aware autoscaling where KEDA can't see internal rewrites, a Responses API 400 traced through the AI gateway, and an AI benchmark where tools were provided but never executed. They merged as #174.

Around 17:00 the main session failed to resume because it ran out of memory (a 1.53 GiB event log, 0.30 GiB of RAM free). Once it came back, the deck revision merged as #175: 69 slides (47 main, 22 appendix) with new slides for a normal loan, architecture zoom-ins, model choice and the SRE Agent, and notes trimmed from 62.7 to under 60 minutes.

> Check whether there's anything to improve against the rubric overall.

#176 added market size ($300M–$500M, a business-plan figure) and credit-cost figures ($3M–5M a year per point of improvement, unverified arithmetic) with their caveats. A reviewer found one slide showing the market figure without its caveat. The guard test had checked both slides' text combined, so the other slide's caveat let it pass. It now checks each slide separately.

> The demo will be added separately, so don't touch the deck.

So #177 only touched the README: the pitch row now matches the build (69 slides, about 59 minutes 53 seconds), with a test that fails if they drift.

Last, #178 added a per-loan profit-and-loss calculator ([`src/opsmetrics/loan_pnl.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/opsmetrics/loan_pnl.py)). A $6,000, 12-month loan at 22.99% APR earns $773 in interest; after funding cost ($244) and expected loss ($155), $375 is left, which is the break-even handling cost. At the original 60% savings target (handling at $1,400) the loan loses $1,025. Break-even needs 89.3% savings, or about 9.3 hours of loan officer time per funded loan. At a 30% approval rate, that's about 2.8 hours per application. The pilot request in [`docs/business-case.md`](https://github.com/freeman9844/ms-ama-04/blob/main/docs/business-case.md) is three months in shadow mode, then six months of limited lending (300 loans, $1.8M).

## Takeaway

Taking a permission away isn't done when it's gone from the code. Incremental deployment keeps the old grant live, so the only real finish line is the live count: `missing 0, extra 0`. Add the narrow grant first, prove it works, and only then remove the broad one, with a guard that refuses to do it in the wrong order. Paths that rarely run, like restructuring and pause, only count as verified once you've actually run them.
