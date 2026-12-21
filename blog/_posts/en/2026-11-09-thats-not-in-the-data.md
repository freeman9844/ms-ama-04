---
layout: post
title: "'Not in the data': missing, or never passed on?"
date: 2026-11-09 09:00:00 +0900
lang: en
ref: day-13
days: "2026-11-09 – 2026-11-10"
permalink: /en/day-13/
summary: "Asked about a rate band's criteria, the review assistant said they weren't in the data. Asking what it needed showed a mix: some information didn't exist, and some existed but never reached the chat. The settlement ledger had unread data too."
---
[The last entry](../day-12/) ended with a chat for the officer's decision tab, designed to answer "not in the data" for anything outside the application snapshot, with the deploy next. This entry starts with exactly that answer. Asked about a rate band's criteria, the review assistant said they weren't in the data. But that answer alone couldn't tell me whether the criteria were missing from the system or existed and were left out of the model's input. So before asking for a fix, I asked what more it would need, and followed the information from the policy decision to the chat input.

## A review assistant on top of a running app

By now the project was a running app getting small improvements. Just after midnight on the 9th, the agent reported a new chat panel live in the console's decision tab. The feature is called the review assistant: an LLM that answers a loan officer's questions about one application and cites its sources. Four test questions were answered, and an address question got "not in the data."

Those four didn't pass on the first try. From the third question on, the one that sends earlier answers along as history, the console returned 403. The console sits behind an Application Gateway WAF, and the source notes in parentheses after every answer made the history text match CRS rule 942430 (12 or more SQL special characters). An anomaly score of 6 crossed the blocking threshold of 5, so rule 949110 blocked the request. The agent didn't turn the WAF off. It added an [exclusion](https://learn.microsoft.com/azure/web-application-firewall/ag/application-gateway-waf-configuration) for just rule 942430 on the `question` and `history.*` arguments to the Bicep, and applied the same exclusion to the live policy right away. After that all four questions returned 200 in 1.8–8.4 seconds, and the console log kept only `officer_chat ... result=ok` lines, never the question text. At 9:31 a.m. the chat model's gpt-6-luna deployment went from 100 to 250 and the chat connection's limit to 250K TPM.

Until the evening of the 10th, several of my messages show me clicking through screens and asking about what I saw: rate bands, alert levels, the ratios on the settlement screen.

## Asking what was missing instead of asking for a fix

At 10:06 a.m. I pasted the assistant's answer back to the agent:

> "I asked the review assistant about 'rate band A' and got: 'The rate band is shown as A (policy decision). However, the specific rate or criteria for band A are not in the data.' What more information would it need to answer properly?"

I didn't ask it to fix the chatbot. I asked what was missing. The reply split the problem in two, and that split was the most useful thing I took from these two days:

> "The answer wasn't wrong. It mixes information the system doesn't have with information the system has but doesn't pass to the chat."

- **Exists, but not passed:** the band table. Policy v3 splits bands only by DSCR: A at 2.0 or more, B at 1.5, C at 1.2, D at 1.0. The chat got the band letter and the application's DSCR, but not the table, so it couldn't say *why* A.
- **Doesn't exist at all:** a real interest rate per band. No code defined "A = x% a year." Monthly repayments used one assumed annual rate of 8% for every band.

So the assistant had been honest. The gap was in what we had handed it.

A minute later I followed up: "How do we make the review assistant able to answer questions about these policy decisions?" The agent sorted such questions into two kinds: what the rule says, and how it was applied to this case. It proposed passing both: the rule text for the version used, and a deterministic trace of the calculation. I typed "yes."

Then came a choice before code. The policy engine was a separate service the console didn't import, so there were three routes: (A) copy the rule files and pure engine code into the console image, (B) store an explanation at decision time, or (C) call a new policy API. The agent recommended A and named its cost: it weakens the separation between console and policy package. B would mean redeploying three components and couldn't explain past decisions. I picked A. The [spec](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-11-09-officer-chat-policy-explain-design.md) came at 10:12 a.m., I typed "approve" a minute later, and a four-task [plan](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/plans/2026-11-09-officer-chat-policy-explain.md) followed, run directly this time because the tasks were few and in order.

One rule in the spec stood out. If recomputing a decision disagrees with the stored one, the chat drops the trace and says why, because that beats showing wrong reasoning. Per-band rates stayed out of scope, so for those the chat would keep saying "not in the data."

## Two new things the chat receives

Here is what the spec decided, in a little more detail. Two keys appear under `policy` in the chat snapshot:

- `rules`: the rule text for the version that made the decision. Product limits, multiplier and unit; the ineligible and referral rules (code, metric, operator, threshold); the rate-band table.
- `trace`: the output of a new `explain()` in the policy engine. For every rule, the actual value, the threshold and the result (`hit`/`pass`/`not_applied`), plus the limit formula and the band decision.

The key point is that the LLM doesn't do the arithmetic. The existing `evaluate()` was changed to build its decision from `explain()`'s output, so the decision and its explanation go through one code path. The policy decision had always come from a deterministic rules engine rather than an LLM ([ADR-003](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-003-deterministic-policy.md)), and now the explanation followed the same rule. Answers gained two source tags: "(policy rules <version>)" for rule text and "(policy calculation)" for this case's numbers. The snapshot also passed `assumed_annual_rate`, so the chat could say the monthly repayment used one assumed 8% rate for every band. Option A's cost showed up in the console image: it now copied the policy package's pure modules and `rulesets/`, plus `PyYAML==6.0.3` to read the rule YAML.

Live, the numbers in the answers matched the rules, and the four questions came back in 2.5–21.5 seconds.

| Question | The chat's answer |
|---|---|
| Rate-band criteria | DSCR 1.76 → B; v3 bands are A 2.0, B 1.5, C 1.2, D 1.0 |
| How the limit was set | monthly inflow × 1.5, product maximum 10,000,000 won, requested 5,000,000 won, 100,000-won units |
| Why R102 didn't fire | revenue volatility 0.06 ≤ threshold 0.5 |
| Actual rate per band | not in the data |

## A rule file under the same name, a 'no contact' card, and unread settlement data

**A rule file had changed under the same name.** Before the deploy, the log shows an English brief I never typed, sent to a "final whole-branch reviewer." It found one issue: on 11/04 a ruleset had been edited in place, changing the product's amount limits but keeping its version label. An old decision would have been "explained" with limits never applied to it. The 10:32 a.m. fix stops explaining those old decisions. Live, all four questions got answers. Band B was explained from a DSCR of 1.76 and the v3 table. The real rate per band was still "not in the data", and now that answer was the whole truth.

**The alert said "high"; the card said "no contact."** In the afternoon I pointed at one loan: the alert was high, "but neither a hardship offer nor a regular missed-payment notice went out?" The agent checked. A hardship offer *had* gone out at 4:13 p.m., after the third instalment was missed, but it was recorded on the collections card further down. The early-warning card, by design, always said "for officer review · no contact with borrower."

Each card was correct on its own, and together they told the reader something false. I wrote back:

> "If a hardship offer was actually sent, it looks like it should be recorded on the alert card that raised the alert. The Early-Warning Agent runs as L4 full self-driving."

**The settlement ledger had more in it than we used.** On the evening of the 10th I asked for more explanation on the settlement reconciliation card, and for ideas: "Beyond cash flow, marketplace settlement looks like another important point." The agent's reply included a list titled "already in the ledger but unused": each channel's payout cycle, ad-cost offsets recorded apart from fees, and deposits from advance-payment companies marked "advance." It was the same shape as the rate band. The data was there; nothing was reading it.

## A display fix for the alert card, a narrower settlement scope, and understanding before building

**For the alert card, a real choice.** The agent took my "L4" at face value and turned it into options. A, display only: keep the behaviour, link the contact to the alert behind it, and fix the "no contact" wording. B, L4 autonomous action: the early-warning agent contacts borrowers itself, even with no missed payment, with more write permissions and revised specs. I picked A. The records don't say why; I can only note that I had just claimed L4 autonomy and then chose not to build it. At 4:51 p.m. the high alert card showed the chain: missed instalment → collections agent → hardship offer sent → rescheduling request waiting for the officer.

**For settlement, I narrowed and let the agent decide the small things.** I wrote "Do 1–3 first." The agent listed decisions it had already made, for me to override: three new metrics in the deterministic ledger code, and policy kept at v3, since changing it would shift every existing evaluation's expected values. It asked only where the agent's recommendations should live. I answered "B". From the spec that followed, I think that meant a field of up to three officer checks, each with evidence.

The [spec](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-11-10-settlement-insights-officer-checks-design.md) defined the three new metrics like this, all computed only from values already in the ledger:

- **Cash conversion days** (`pg_cash_conversion_days`): each platform's standard payout lag (order date → bank deposit), weighted by its share of settlement totals. The ledger has no order dates, so the screen labels it an estimate based on standard payout cycles.
- **Ad-offset rate trend** (`pg_offset_rate_trend_pp`): monthly offsets ÷ settlement totals, the last three months' average minus the three before, in percentage points.
- **Suspected advance payment** (`pg_advance_share`): for each settlement that never reached the bank account, look for another deposit of 75–95% of its amount in the 10 days before its payout date. The rule doesn't depend on memo keywords.

The non-goals were clear too: the console and agents never recompute settlement values (they come from one module), the checks never order an approval or rejection without evidence, and raw details like individual unpaid amounts or advance-payment company names never go to the LLM.

Before showing me the spec, the agent had a separate reviewer read it. The brief is one I want to reuse:

> "You will not be able to talk to the person who wrote it. … Report only the questions you'd still need answered before you could plan this well."

The agent answered the reviewer's three questions in the spec and listed its answers for me to check. I said "yes."

The [plan](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/plans/2026-11-10-settlement-insights-officer-checks.md) had nine tasks, and this time the agent recommended subagents, because the tasks leaned on each other's interfaces. Each task went to an implementer, then a task reviewer. Three tasks needed one fix round. The Task 3 review found a Critical: a new required field broke two orchestrator tests outside the diff. The Task 4 brief then carried it forward as an "Important regression lesson from Task 3." The final whole-branch review said "with fixes": one metric counted settlements where the spec said amounts (the advance share was changed to weight by amount), the docs pointed to the wrong tab, and one analyst instruction was missing. After a fix wave and a re-review, a run over seven test folders (not the whole suite) passed 2,896 tests, plus one known, unrelated docs failure. At 11:47 p.m. the agent asked before deploying and pushing, and I approved.

**Two smaller moments on the 10th also put understanding before building.** For a "no NSG" security warning, the agent found the cause before adding anything: four subnets had no NSG in our Bicep, so a tenant policy kept attaching empty ones. It added our own NSGs with default rules only and deleted the orphans. An [NSG](https://learn.microsoft.com/azure/virtual-network/network-security-groups-overview) filters traffic at the subnet, and even with no custom rules it carries Azure's default rules (allow inbound from the VNet and load balancer, deny inbound from the internet). So ours behaved exactly like the empty ones and could be swapped in with no service impact. The real problem was that [Azure Policy](https://learn.microsoft.com/azure/governance/policy/overview) had attached those, so our template didn't know about them: every provisioning detached them, and the warning showed until the policy reattached them. The 11:12 a.m. commit added four NSGs to [`network.bicep`](https://github.com/freeman9844/ms-ama-04/blob/main/infra/modules/network.bicep) and pinned it with a [test](https://github.com/freeman9844/ms-ama-04/blob/main/tests/infra/test_network.py) (`test_every_subnet_has_owned_nsg`): all six subnets attach our NSGs, and the internal ones have no custom rules. Live, instead of a full provisioning, the agent ran `az network nsg create` and `az network vnet subnet update --network-security-group` per subnet to reach the same state, and the console and smoke check still passed. And when I asked about moving JSON processing to a [Fabric medallion](https://learn.microsoft.com/fabric/onelake/onelake-medallion-lakehouse-architecture) pipeline (a lakehouse layered raw → cleaned → aggregated), it advised against putting Fabric on the real-time path and suggested a read-only analytics layer instead. Nothing was built.

Looking back, "not in the data" was the best answer the assistant could have given. It didn't make up a rate; it marked the edge of what it had been given. My part was to ask what lay past that edge, and the agent's part was to say which pieces were missing and which were just unconnected.

## Takeaway

When an AI feature says "that's not in the data," ask what it would need, and have the agent separate what doesn't exist from what exists but was never passed along.
