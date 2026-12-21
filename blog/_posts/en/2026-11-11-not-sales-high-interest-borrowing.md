---
layout: post
title: "Not sales, but high-interest borrowing"
date: 2026-11-11 09:00:00 +0900
lang: en
ref: day-14
days: "2026-11-11"
permalink: /en/day-14/
summary: "My request for more realistic 13-week post-loan replay data didn't say which risk it should show. The agent came back with four gaps, and one sentence from me about what was actually wrong set the direction for the rest of the day."
---
In [the last entry](../day-13/) I approved the deploy and push of the settlement-card work late at night, and this day's morning started with a deploy too. Then came the real job, a one-line request to make the 13-week post-loan replay look like a real seller. That request didn't say what more to generate, or which risk the data should show. A drop in sales and a reliance on expensive borrowing raise different questions for an officer. Only after I named the risk could I review the generated data and the action attached to it together.

## A morning that started with a deploy, then the real job

My first two messages were "again" at 8:07 a.m. and "keep going again" at 8:35 a.m. The deploy history says the first attempt failed on a temporary local DNS problem and was run again; I think my "again" was that rerun. By 9:09 a.m. the agent reported the feature deployed, checked on the live screens and pushed, and the test run reported 2,897 passing. At 10:08 a.m. I asked the agent to check my IP and whether the console was reachable. It found that my current IP wasn't on the WAF allow list, so the console was answering 403. That allow list is a [custom rule](https://learn.microsoft.com/azure/web-application-firewall/ag/custom-waf-rules-overview) in the Application Gateway WAF policy that blocks console requests from anything but an operator IP. The deploy records for this day note several times that the carrier's outbound IP kept changing, so the window had to be reopened or the allowed IPs reset. It added `<my-ip>` to the list and confirmed both pages now returned 200.

Then the actual job. After a loan is approved, AMALend replays 13 weeks of the seller's cash flow week by week, so the early-warning agent has something to watch. I wanted that replay to look more like a real marketplace seller.

## A one-line request, a list of four, and a one-sentence answer

The request was one line:

> "Please make the post-loan 13-week replay data more realistic, closer to real marketplace sellers."

The agent first checked how the data was generated, and a minute later it came back with four ways it fell short:

1. Settlement deposits arrived exactly as the ledger said. Underwriting data had timing gaps, offsets and advances; the post-loan data had none of them.
2. Repayments ignored the approved terms. A fixed 287,000 won left the account every time, and there was no deposit for the loan itself.
3. The distress scenario was mechanical: 1.5 million won borrowed every two weeks, 70,000 won repaid every Friday, default around day 70–80, the same for every seller.
4. There were no marketplace events at all: no settlement holds, return spikes or fee increases.

All four were fair. But I think a list like that has a quiet risk. If I'd answered "go," the agent would have weighed the four points however it saw fit. A minute later I answered with one sentence instead:

> "It's not sales changes — the results get worse from high-interest borrowing alone."

That sentence is where this post's title comes from. It was a complaint about what the data already did. In every seller that went bad, the only thing that went wrong was borrowing. No sales slump, no held payout, no wave of returns. Just high-interest loans stacking up until default. Real sellers, I think, usually end up borrowing at high rates because something else went wrong first.

## My sentence in every brief, and what went sideways around the plan

The direction itself held all day. At 10:29 a.m. the agent turned my sentence into a choice:

- **Option A:** every distressed seller follows the same path. Sales fall 30–50% below expectations in weeks 1–4, then high-interest borrowing starts around week 5.
- **Option B (recommended):** each seller gets its own marketplace cause: unsold seasonal stock, a platform holding settlements, a return spike, rising ad spend and fees. Borrowing appears only afterwards, and only in some sellers; one seller gets worse without borrowing at all.

I picked B. The next question was scope: change only the data, or the data and the agent. The second option added a post-loan settlement ledger and had the early-warning agent show a cause on the alert card, for about twice the work. I picked that too.

From then on I could see my sentence in places I never typed it. The brief for a read-only code-mapping subagent asked for "high-cost borrowing only as a later consequence." The Task 3 brief opened with "Today the 13-week post-loan replay only worsens through high-cost loan stacking." The early-warning agent's new instructions had to include, word for word, "차입은 대개 결과다" ("borrowing is usually the consequence"). The final reviewer's brief summed up the goal as "user's complaint: replays must not worsen only via high-cost borrowing."

What went sideways was everything around that plan.

**The plan changed one thing, and said so.** The [spec](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-11-11-postloan-replay-realism-design.md) was approved at 10:45 a.m. and the [plan](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/plans/2026-11-11-postloan-replay-realism.md), ten tasks, arrived at 11:02 a.m. It flagged one difference from the spec: cost increases would be detected only through the settlement deduction rate, because ad and shipping costs leave once a month and can't be compared week by week. I approved the plan and chose subagent execution.

**The network dropped twice under subagents.** At 3:46 p.m. the Task 6 implementer failed after 518 seconds with zero turns: a DNS error while reaching the model API. At 5:06 p.m. the Task 8 implementer failed the same way after 1,092 seconds.

**The final review found a seam.** By 6:27 p.m. all ten tasks had passed their own reviews, Tasks 3 and 5 only after a fix round for three Important findings each. The whole-branch review still came back "Ready to merge: With fixes": 0 Critical, 1 Important, 5 Minor. The Important one: the cause the early-warning agent picked never reached the collections agent. Each task had passed its own review, but the hand-off between two of them was missing.

## Four sellers and four new triggers in the spec

Here is the shape my one sentence took in the spec. Four sellers get worse for four different reasons; in each story, changes in orders or settlements show up first, and borrowing appears only as a consequence.

| Seller | What happens first | Expected cause |
|---|---|---|
| Fashion apparel | weeks 2–5 orders fall to 60% of normal, then ad spend ×1.8 | primary sales slump; secondary cost increase, high-interest borrowing |
| Digital devices | weeks 3–6 the main open market holds payouts, released in one lump in week 7 | primary settlement hold; secondary high-interest borrowing |
| Fashion apparel | weeks 3–8 return rate 4% → 20–25% | return spike (no borrowing) |
| Food | from week 3 ad spend ×2, ad-offset rate 3% → 10–12% | primary cost increase; secondary high-interest borrowing |

Bank deposits alone can't show this, so the mock API gained `GET /pg/flow`, which returns the post-loan PG settlement ledger and order data (plus the eight pre-loan weeks as a baseline). Deterministic code then computes four new triggers. The spec's starting values were:

- `sales_slump`: three weeks of orders below 0.75 of the pre-loan eight-week weekly average
- `settlement_hold`: weekly held amount at 30% or more of the expected weekly settlement
- `return_spike`: return rate at twice the baseline and at least +5 points, two weeks running
- `cost_surge`: deduction rate at baseline +4 points for two weeks running, or ad and shipping withdrawals at 1.5× baseline (the plan later kept only the deduction-rate condition, for the reason above)

One acceptance condition came with them: the four new triggers must never fire for any of the 17 stable demo sellers. The calculation went into a new module, [`ledger_monitor.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/agents/ledger_monitor.py). The early-warning agent got a new `get_settlement_ledger` tool that returns only per-platform, per-week totals, and picks one primary cause and zero to two secondary ones. The grounding check sends an alert back if none of the primary cause's signals cites that cause's own metric (for a settlement hold, the weekly held amount). The spec sketched the console's alert card like this (Korean in the original):

```
[Warning·High] Week 3 alert   Primary: settlement hold   Secondary: high-interest borrowing
 - Coupang payouts 0 won two weeks running, 12.4M won held (W:3:held, W:4:held)
 - Week 5 lender deposit 1.5M won (W:5:loan_proceeds)
 Recommendation: contact the borrower
```

Evaluation changed with it. Ten cause paths, scored by `cause_accuracy`: does the primary cause of a path's **first** alert match the expected one? The reasoning was that the first judgment the officer sees has to be right. A miss fails as `ew_wrong_cause`.

## Retries that checked first, a closed seam, and borrowing in second place

**For the DNS failures, I said "retry," and the agent checked before retrying.** I typed "retry" at 3:57 p.m. and again at 4:00 p.m. The records don't show why I sent it twice. Before re-dispatching, the agent confirmed the working tree was clean and nothing had changed, then sent Task 6 out again. It finished at 4:21 p.m. with 4,571 tests passing; the count had jumped from the morning's 2,897 mainly because Task 3 widened one parametrized test matrix to five scenarios, adding 1,656 tests. Task 8 was a different case. That implementer had committed its console change before the connection dropped, but never wrote its report. After my "keep going again" at 5:33 p.m., the agent re-ran the full suite itself (4,577 passed), prepared a substitute report and sent the commit to review. Both times my message was just "retry" or "keep going," and both times the agent checked the state before doing anything.

**For the seam, one fix agent and a narrow re-review.** The cause now reaches the collections agent, a stale "loan stacking" sentence in the docs was fixed, and a possible false alarm when expected orders were zero was closed off. Two minor items were left as comments and docs instead, because fixing them would mean changing all four scenarios or existing metric definitions. The scoped re-review came back clean, with 4,589 tests passing.

**Then the live check.** I approved deploy and push at 6:55 p.m. At 8:07 p.m. the agent reported fresh replays in the live environment. The first alert's primary cause was sales slump, settlement hold, return spike and cost increase for the four sellers. High-interest borrowing showed up as the secondary cause for three of them and not at all for the return-spike seller. The stable seller had zero alerts in 13 weeks. Borrowing was still in the story, just second.

The evening flipped the roles. At 8:08 p.m. I wrote a long message defining the two post-loan agents: early warning finds signs of trouble before they grow, and collections supports customers who are struggling. A missed payment should produce only a proposal, which an officer approves, modifies or rejects. This time the agent restated my request first. It opened with "Here's a summary of what you asked for. If anything is wrong, please correct me," then laid out the summary and listed how it differed from the current structure. It was the same move I'd made that morning, from the other side. It also caught a demo trap at 8:38 p.m.: fair contact hours (8 a.m. to 9 p.m.) were checked against the real clock, so a demo after 9 p.m. would hold every automatic notice. I chose the simulated clock. The [spec](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-11-11-postloan-escalation-approval-design.md) was approved at 8:41 p.m., an 11-task [plan](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/plans/2026-11-11-postloan-escalation-approval.md) followed at 8:58 p.m., and it went to subagents again. By 11:48 p.m., Task 10 had passed review and Task 11 was running.

Looking back, my first request was the vague one, and the one-line reply after it did the steering. A list of four true problems was useful, but it didn't say which one I cared about. Only I could say that, and once I did, the agent carried that sentence into subagent briefs, the final reviewer's brief and, finally, the early-warning agent's own instructions.

## Takeaway

When the agent hands you a list of problems, answer with the one sentence that names what's actually wrong, then look for that sentence in every brief that follows.
