---
layout: post
title: "Who puts 80.2% in the answer?"
date: 2026-11-21 09:00:00 +0900
lang: en
ref: day-20
days: "2026-11-21"
permalink: /en/day-20/
summary: "AI opinions stopped proposing loan amounts, and the server took over verdicts and money in the officer chat. A paired settlement experiment then showed one number still left to the model."
---
[The last entry](../day-19/) followed a one-won debit through the repayment ledger and ended by checking that the review screen no longer presents expected settlements as money already in the account. This time I was back on the review side. I asked the officer assistant for the full-request opinion, the settlement reconciliation rate, and the next check. It told me to defer judgment and to compare unmatched settlements with bank transactions. It did not tell me the rate I'd just asked for.

That answer came at the end of a day spent on one rule: the AI gives an opinion on the amount the seller actually requested, and never invents a different loan. Most of the day went into finding where that rule leaked.

## A full request, not a counteroffer

The new opinion has three outcomes for the full request: recommend approval, defer, or don't recommend approval. The requested amount, the policy limit and the officer's actual approved amount stay separate facts. The opinion validator has to tell these two sentences apart:

- “The evidence is insufficient to approve the full request of KRW 5 million.” Allowed: it describes the request.
- “Instead of approving KRW 5 million, I recommend lowering the loan to KRW 3 million.” Blocked, even when KRW 3 million is exactly the policy cap.

The second sentence is the trap. A counteroffer at the cap looks grounded, because that number really is in the data. It's still a new loan amount. An independent review then noted that our acceptance test ran under a KRW 5 million cap, so it doesn't prove the first sentence passes under a 3 million cap; that gap remains. A negation (“I do not recommend lowering it to KRW 3 million”) was also flagged. We ruled that this is correct: an opinion shouldn't name an alternative amount even to reject it.

The operations metrics got the same rule: an officer approving less than requested no longer counts as agreeing with a full-approval recommendation.

## The chat must not cast a second vote

The officer chat leaked in its own ways. Reviews reproduced it: with a stored “don't recommend” opinion, the chat could still say “I recommend approving the full request.” For a KRW 5 million request with a 3 million cap and no officer decision yet, it could say “the policy limit is KRW 5,000,000” or “the approved amount is KRW 3,000,000.”

So the server now writes the verdict sentence from the stored opinion, and renders amounts from their named fields. The model only selects evidence by field name. If any selection is invalid, the server drops the whole selection rather than display unverified prose.

The first version overcorrected. Anything containing an amount looked like a possible counteroffer, so a reviewed instruction such as “Match the KRW 7,000,000 deposit to the settlement statement” was dropped, and “What loan size was recorded in KRW?” was quietly rewritten as a request for advice. After both were fixed and deployed, the same deposit check in a different word order (“Compare the deposit of KRW 7,000,000 with the statement”) was still blocked. Each fix got a test in both languages, plus a case where the same sentence also says “lend KRW 3,000,000” and must stay blocked.

## Same request, different deposits

With that deployed, we ran two synthetic cases through the new console's chat path, the policy service and real models in Azure. Both used the same seller, a six-month request for KRW 5 million, and the same marketplace and settlement records. In the second case we reduced selected bank deposits by a total of KRW 1,822,888.

| | Original deposits | Reduced deposits |
| --- | --- | --- |
| Settlement amount matched to deposits | 100% | 80.2% |
| Policy outcome | Eligible | Refer for review (R108) |
| Policy limit | KRW 5 million | KRW 5 million |
| Reviewed AI opinion on the full request | Defer | Defer |

The limit didn't move, but the question for the officer did. Even in the matched case, the AI asked whether upcoming payouts would actually arrive as repayment funds. In the reduced case, the unmatched portion is a reason to check the statement, timing and destination account; it is not proof of a loss. Neither case asked the AI for a smaller loan, and neither got one.

## What exactly is the denominator?

The unit behind that percentage is **won, not rows**. For each eligible settlement we look for an unused deposit from the same platform, for the same net payout, booked between the payout date and three business days later. We divide the sum of matched net payouts by the sum of eligible net payouts. A deposit can only be used once. Recent payouts still inside the waiting window are excluded rather than counted as missing.

Here's a small example, separate from the Azure run. Suppose ten payouts have all had time to arrive: nine for KRW 10,000 each and one for KRW 910,000. Match the nine small ones and the **count** says 9/10, or 90%. But only 90,000 of 1,000,000 won has been reconciled: the **amount** says 9%. That matters to an officer looking for cash available for repayment. Neither figure explains the large payout.

One trap in the paired run was to read the unchanged limit as “the marketplace data made no difference.” It did: policy returned a reason to investigate in one case only. The limit is the ceiling the policy calculated; the review asks what we still need to know. The same verdict can come twice for different reasons.

## A number the model could leave out

By then, the verdict and the R108 next check were both server-rendered. The rate wasn't: it reached the answer only if the model selected that field. In the 80.2% case it didn't, and an empty selection is valid.

We kept that boundary and didn't add “always state the number” to the prompt. When the question explicitly asks for the reconciliation rate, the server formats the recorded ledger ratio itself: `0.802` becomes `80.2%`. Zero is `0%`; a missing rate is “not recorded,” not zero. Other evidence can still come from valid model selections.

## The smallest test doesn't need a convincing model

For the local regression I wanted a *bad* model answer: an unknown field followed by `90%`, while the stored ratio was `0.802`. The expected answer contains `80.2%` exactly once. Neither `90%` nor the unknown field may reach the screen. In another case the model selects the rate itself, and the server must not print it twice. These tests exercise the boundary even if tomorrow's model happens to choose well.

Zero and missing needed separate cases. A recorded zero is a measurement: eligible payouts existed, but none of their value matched. With no usable denominator, there is no rate. Showing both as `0%` would quietly turn “we don't know” into adverse evidence. We changed how evidence is displayed, not the policy rule or the officer's decision.

The full local suite ended at 5,628 passed, 140 skipped, none failed, after we narrowed a long-failing README link check to stop expecting four presentation documents.

## Takeaway

We checked different things, and each proves something different. The paired Azure run produced the 80.2% ledger value and exposed the omission. Local tests covered 80.2%, zero and missing data. On the deployed console, a real chat answer of **100%** matched the detail page. We didn't repeat the 80.2% case on the final screen, so that stays on the list as demo evidence to collect. Knowing which check proves which claim is part of the fix.
