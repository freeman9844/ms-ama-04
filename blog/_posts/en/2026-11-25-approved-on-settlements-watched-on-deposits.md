---
layout: post
title: "Approved on settlements, watched on deposits"
date: 2026-11-25 09:00:00 +0900
lang: en
ref: day-22
days: "2026-11-25"
permalink: /en/day-22/
summary: "A loan approved because settlements reconciled was monitored only on bank deposits. The reason for approval could disappear without a single alert."
---
[The last entry](../day-21/) ended on the evening of the English/USD cutover, with the deletion-proof rule setting the order of a demo data reset. This time the story is about underwriting and post-loan monitoring. A synthetic seller had too thin a cash buffer to pass on bank records alone. The new USD rules let fast, fully reconciled marketplace settlements stand in for that buffer, so the loan was approved. From the third week the seller started selling its main platform's payouts to an early-payout lender. The advance reached the bank account labelled "Marketplace payout," and deposits barely dropped. A monitor that looked only at the bank account saw nothing unusual for thirteen weeks, even though the fact we'd approved the loan on was gone.

## The same data on both sides of the loan

That day I asked for capstone scenes showing how settlement and marketplace data change bank-statement lending. Underwriting got new substitution rules. Then I asked whether post-loan monitoring should change as well. Of the ideas the agent proposed, I picked three: watch the approval basis, compare early detection, and suppress false alarms.

The design fixed the comparison before any code was written. Every week the monitor computes two sets of triggers from the same transactions: a **bank-only track** using the existing detector formula, and a **full track** that adds the settlement ledger, marketplace orders and the approval basis. Same weeks, same thresholds; the full track gets no thresholds of its own. Only the full track raises alerts and calls the investigating agent. We rejected running the agent on the bank-only track as well: it would double model calls on a deployment already prone to 429s, and the comparison would differ on every run.

So the bank-only column shows what the old detector *would have flagged*, not what an officer or agent would have decided.

## A substitution has to leave a trace

The first gap the design review found wasn't in monitoring at all. A substitution that let a rule pass left nothing in the saved decision. After approval, nobody could tell from the loan which data it rested on, so nothing could watch it.

We now store the applied substitutions with the decision. At loan registration each one becomes an `approval_basis` entry: the metric to watch, its value at approval, and a floor.

| Substitution | What it stood in for | Watched weekly | Breach below |
|---|---|---|---|
| S003 fast, reconciled settlements | thin cash buffer | settlement reconciliation, last 21 days | 0.95 |
| S005 ledger confirms revenue | under-reported tax filings | same ratio | 0.90 |
| S004 long marketplace record | volatile revenue | last 3 weeks' orders ÷ same weeks last year | 0.75 |

S003 required a reconciliation ratio of at least 0.98 at approval; the monitoring floor of 0.95 leaves a margin. S004 is subtler. It passes on tenure, review count and rating, and those don't fall after a loan. What S004 *assumes* is that the revenue swing is seasonal, so we watch whether orders still follow last year's pattern. If there are no prior-year orders, the status is "unknown" and no trigger fires. Missing data is not a breach.

A breach of S003 or S005 points to a new cause, `settlement_assigned`, unless a settlement hold appears that same week. We didn't fold it into the existing hold cause. A hold means the money arrives late; an assignment means it goes to another creditor. The officer has to do something different about each.

## An explanation must not erase a slump

The opposite scene was a camping-gear seller whose sales peak in autumn. Over a winter loan, deposits fall week after week and the bank-only track flags `inflow_drop`. The full track may mark that drop "explained" only if both of these hold:

1. deposits over three weeks are at least 0.95 × the net settlement payouts scheduled for that period: less money arrived because less was due;
2. orders per business day are at least 0.75 × expected, with the expectation adjusted by last year's orders when the season is pronounced.

The second condition is what makes this safe. Without it, the rule would be a polite way to delete a real sales slump. During implementation we added one more guard: no explanation in any week where the full track itself raises `sales_slump`. A due-date shortfall is never explained. And the existing post-loan cause tests had to pass unchanged.

The design first named a surf-and-ski apparel seller. It didn't work: winter is peak season for ski wear, so sales *rose* right after the loan and there was no drop to explain. The plan switched to camping gear, whose sales fall sharply from December to February, and recorded the change.

## Where the scene broke, and what we didn't touch

With the scene pinned, the bank-only track raised `inflow_drop` for the payout-selling seller in week 13 (three-week ratio 0.696). The cause was an edge of the simulation: the early-payout lender only bought payouts that settled before the replay ended, so advances thinned out in the last week. Moving the start day (we tried five values) didn't help, and changing thresholds would have shifted the bank-only formula we'd promised to keep. Instead the simulator got a parameter that lets the lender keep buying payouts settling after week 13, passed only by this scenario. Its default keeps every other seller's ledger unchanged; week 13 became 0.837, with the start day and thresholds untouched. The deviation went into the plan document with the reason.

I count this as fixing the data generator, not tuning the detector. A real lender doesn't stop buying payouts because our replay window closes.

## What each check showed

Offline, scene tests pin the first trigger week for each track. One test proves the bank-only track equals the old detector when no ledger is present. After the merge we deployed and replayed the scene loans one at a time in Azure:

| Scene | Bank-only | Full track |
|---|---|---|
| Payout seller (S003) | no trigger in 13 weeks | week 3 `basis_breach`, cause `settlement_assigned` |
| Camping gear (S004) | `inflow_drop`, weeks 8–13 | none; all six weeks explained |
| Three earlier-detection sellers | weeks 6, 4, none | weeks 5, 3, 4 |

One replay differed from its offline pin: the bank-only track caught a settlement-hold seller in week 4, not week 5, because the production repayment schedule and replay timing differed. The full track was still earlier. And when filtering scene applications by submission time, we had to compare in KST: stored times carry a +09:00 offset, and comparing them with a UTC string mistook an earlier replay for the new one.

These replays show that the deployed pipeline stores the approval basis and records both tracks on real loan documents. They don't show that alternative data detects real-world risk earlier. The sellers are synthetic, built to produce these scenes. The bank-only column is a detector's output, not an officer's judgment.

## Takeaway

If a rule lets alternative data stand in for a missing requirement, write down which data, at what value, and keep watching it after the money goes out. Any rule that *explains away* an alarm needs one condition that a real problem would still fail.
