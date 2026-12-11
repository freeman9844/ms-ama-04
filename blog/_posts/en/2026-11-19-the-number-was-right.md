---
layout: post
title: "The number was right. Was the money there?"
date: 2026-11-19 09:00:00 +0900
lang: en
ref: day-18
days: "2026-11-19"
permalink: /en/day-18/
summary: "Every cited number in an opinion can be correct while its conclusion treats an expected settlement as cash. So the reviewer now gets the key evidence directly, cited or not, and gives a verdict on the whole opinion."
---
In [the last entry](../day-17/) I made the customer screens honest about whose application it was and how far it had really got. This time the question was what an officer would learn by opening it. If the AI repeated the figures already on screen, the officer still had to do the underwriting work from scratch. And an expected settlement can match the ledger exactly without having reached the bank account, so a numeric check could pass even when the repayment conclusion was wrong. We asked the analyst to compare bank and marketplace evidence and gave the reviewer a separate verdict on the opinion as a whole.

## From a list of metrics to an opinion

The request was short: stop summarizing and give the officer an opinion, using marketplace sales performance as well as cash flow. The old analyst instructions explained why the summaries read like a list. They prescribed six parts in a fixed order, from repayment capacity to what would change the result. Every number appeared. What mattered in *this* application didn't.

Before touching code, the agent sketched a better first paragraph. Recent inflows suggest capacity to repay, but expected settlements that returns or cancellations could still reduce aren't cash yet, and a good rating doesn't remove that risk. So the key check is matching the next settlement to an actual deposit before the repayment date. Missing marketplace data is stated, not held against the seller. Approval rules, limits and rates stayed out of scope.

One synthetic seller shows why this matters. We had four months of bank observations and a marketplace account open for 24 months. The longer history gave context to the short bank record. It didn't tell us what would happen if the seller's only sales channel stopped settling.

## Why a prompt line wasn't enough

The obvious fix was another line in the analyst prompt: “use more marketplace data.” But the analyst already had ratings, review counts and refund rates, and a code check already compared every cited number with the evidence. What was missing came *after* that check: can two correctly quoted figures support the sentence connecting them? The reviewer could reject individual claims but not the summary itself.

So we changed both agents. On output, the reviewer now returns `summary_supported`, a verdict on the whole opinion. A negative verdict sends its reason into the next revision even when every claim passes. The three-round limit still applies, so an opinion can finish with an explicit review failure: a rejected paragraph, not a rejected loan. On input, the reviewer receives the available marketplace aggregates whatever the analyst cited.

## The gap the first version missed

The first version stopped there, and an independent review of the uncommitted diff found the hole. Marketplace figures, including the expected settlement, reached the reviewer. The share of past settlements actually matched to bank deposits arrived only if the analyst cited it. The review tested this directly: the same draft, claiming past settlements had been deposited in full, with only that ratio changed from 100% to 90%. Both passed the numeric check, and the reviewer's input was identical. One sentence was true, the other false, and no model could have told them apart.

The fix was to always send the core cash evidence as well: the debt-service coverage ratio (DSCR), cash-buffer days and the reconciliation ratio. The same review flagged a second risk: a rating backed by zero reviews could be read as a positive signal. The reviewer now sees the review count next to the rating, and its instructions reject opinions that lean on a rating with no or few reviews.

## What the tests prove, and what they don't

The regression tests are deliberately small. One makes the reviewer accept every claim but reject the summary for treating an expected settlement as cash, then checks that the reason reaches the analyst's next turn and the second round passes. Another keeps the draft fixed and sets an *uncited* reconciliation ratio to 0.9, then 1.0; the reviewer's input must follow it. A third confirms the reviewer still sees a zero review count, and that an application without marketplace data yields an empty market section, not a negative signal.

Locally, 5,463 tests passed with 140 skipped, and both pull-request checks passed before the merge. That proves the contract: what the reviewer sees and where its reasons go. It doesn't show that a real model writes better opinions; the plan explicitly ruled out quality claims without a paid evaluation.

## Reading the result, not just the score

After deployment we ran that evaluation once. The four-month seller got this opinion from the deployed analyst. Policy referred the application because all sales came through one channel. DSCR was 2.06 but fell to 1.069 after owner withdrawals. Past settlements had fully reconciled, and the rating was 4.8 from 151 reviews. Even so, the opinion didn't count roughly 2.19 million won of expected settlements as cash or treat the rating as a repayment guarantee. It asked the officer to confirm, before the next repayment, that the settlement actually arrived, and what would replace that one channel if it stopped. Every number was right, and this time so was the conclusion: a document to check, a time to check it, and a reason.

## What the two configurations actually measured

We held the reviewer fixed at `gpt-5.6-luna` and changed the analyst. “Evidence check” is the deterministic code check; “review passed” means the independent reviewer accepted the opinion. Neither is a loan approval.

| Analyst | First-round evidence check | Final review passed | Mean rounds | Estimated cost per opinion |
|---|---:|---:|---:|---:|
| `gpt-5.6-sol` (deployed pairing) | 10/11 | 11/11 | 1.27 | $0.1759 |
| `gpt-5.6-luna` (comparison) | 2/11 | 9/11 | 2.00 | $0.0164 |

The report listed three failure flags: two comparison opinions failed review, and one of those also failed the evidence check. Three flags were not three failed applications. The comparison analyst was far cheaper even after more revisions; the deployed analyst needed fewer corrections, and all its opinions passed review. “The better model” would hide both facts. The whole run cost an estimated $2.27, including a separate judging model, and that excludes an officer's time.

## A reachable console isn't evidence of a new opinion

We deployed the Functions code that generates opinions and the evaluation image; the console image didn't change. After the deployment window closed, the smoke check passed and the console returned HTTP 200. That proves the access path. The new opinions and their round results prove the model used the revised contract. Stored opinions stay as they were.

A later review of the write-up surfaced one more distinction. If there's still no opinion after one retry, the application stops. An opinion that exists but hasn't passed review reaches the officer with its outstanding issues marked. One comparison opinion used all three rounds without passing: it would arrive flagged, not block the application. None of this proves officers decide better; for that we'd have to watch what they do with the opinion.

## Takeaway

Ask the agent to show one case where every number is correct but the conclusion is wrong. Then read the revised output: does it tell a person what to check next?
