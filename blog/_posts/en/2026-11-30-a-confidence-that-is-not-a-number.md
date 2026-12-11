---
layout: post
title: "A confidence that is not a number"
date: 2026-11-30 09:00:00 +0900
lang: en
ref: day-27
days: "2026-11-30"
permalink: /en/day-27/
summary: "The classification model came back to the USD path the same afternoon the cutover post said it was gone. A final review found that evaluation and production retried differently, and a fresh review found a confidence value that passes every threshold check."
---
[The last entry](../day-26/) included a stated limitation among the re-run numbers: USD underwriting classified transactions with rules alone, and on 144 hard bank memos (English descriptions the rule keywords don't match) that meant 22.2% accuracy. It also said there was a condition for bringing a classification model back. That condition turned out to be me, on the afternoon of the 30th:

> Use the Decision-1.1 classification model on the USD path too. USD is the default path.

## Porting the pipeline, not rebuilding it

The semantic pipeline already existed from the KRW product. Rules run first. Only memos they can't label go further: they are pseudonymized, normalized and de-duplicated, then sent to Microsoft Decision-1.1 with a fixed list of choices plus `cannot_tell`. Abstentions, answers below a confidence of 0.7 and errors go to one fallback call to a small general model, `gpt-5.6-luna`. Anything still unknown stays unclassified.

So the work was mostly translation of intent rather than code. The reference phrases for each label were rewritten in English for US marketplace sellers. The cache skips transfers and pseudonymized tokens, as before. And one rule stayed fixed: if anything in the classification step throws, underwriting continues on the rule labels and records the error. Classification can make a decision better informed; it can't block one.

## What the numbers say, and what they don't

The agent re-ran the classification evaluation on USD data, with the rules alone and the production setup side by side on the same answers.

On the 144 hard memos, accuracy went from 22.2% to 84.7%. Over all 9,737 transactions it went from 98.85% to 99.77%, and macro F1 from 0.778 to 0.920. The production setup made 88 model calls for ten applications: 82 to Decision-1.1, plus 6 fallbacks. The whole run cost less than a quarter of a cent.

The remaining errors were more interesting than the gains. Four social-insurance memos, things like a pension contribution and a health plan premium, were labelled `tax`. The model wasn't confused; the label list has no social-insurance label, and the closest one maps to `tax`. Two memos from high-cost lenders stayed unclassified, and those are the ones that matter, because only `loan_repayment` and `high_cost_lender` change the debt service in DSCR. That's also why a label-accuracy number isn't a DSCR number, and the limitations page now says so.

## The retry that only evaluation had

Before merging, a final review compared the evaluation path with production line by line. They called the same client, but not in the same way. In evaluation, the HTTP transport retried throttled and gateway errors (429, 502, 503, 504) up to three times and metered every attempt. In production, the client didn't retry at all. Under load, a throttled call in production would go straight to the fallback model, so the 7.3% fallback rate we were about to publish would have understated production.

The fix went in both directions. The production client now retries the same codes with the same 2, 4 and 8 second backoff. The evaluation backend turns the client's own retries off, because its transport already retries and counts each one; otherwise every throttled call would be retried twice.

The same review caught a sentence in the docs. It said the demo seller's one unresolved transfer was labelled as a supplier payment. Nobody had seen that. The database holding applications is reachable only from the private network, and the deploy check had stopped at a 200 on the dependency trace and a passing smoke run. The sentence now says the label wasn't observed, and that the demo's DSCR is unchanged *unless* the label is one of the two that count.

## Reading it like an examiner

In the evening I asked for one more review, as if seeing the repository for the first time. Most findings were wording, but one was a real bug.

The client validated Decision-1.1's answer by checking that the choice was known and that the confidence was a number. JSON from the service can contain `NaN`, and Python's parser accepts it. `NaN` is a float, so it passed. Then the pipeline asked whether the confidence was below 0.7. Every comparison with `NaN` is false, so the answer was treated as confident, and it skipped the fallback. A value that should mean "no idea" was handled as certainty.

The fix is a range check: the confidence has to be a real number from 0 to 1, and booleans are rejected too. The tests send raw JSON bodies, because the HTTP library refuses to serialize `NaN` for you. That's part of why this case had never been tried.

Two other findings changed the presentation rather than the code. The decision we're asking for, approval to start a shadow-mode pilot and agreement on its pass criteria, used to appear only on the last slides. It's now on the second slide as well. And the white paper, which lived only in the repository, is now published on this site.

## Takeaway

When evaluation and production share a component, they should share its policies too: retries, timeouts and fallbacks decide what a published rate means. And check values against the shape your comparisons assume. `NaN` passes every "is it below the threshold?" test by failing it.
