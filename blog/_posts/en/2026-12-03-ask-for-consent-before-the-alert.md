---
layout: post
title: "Ask for consent before the alert, not during it"
date: 2026-12-03 09:00:00 +0900
lang: en
ref: day-31
days: "2026-12-03"
permalink: /en/day-31/
summary: "I wanted repayment plans to adjust themselves when a seller's cash-flow alerts stayed high, without waiting for the customer. The agent flagged why that was risky, offered a few ways around it, and we moved consent from the alert to the application."
---
At the end of [the last entry](../day-30/) I asked which agents actually run during post-loan monitoring. In the afternoon of the 3rd I asked the agent to walk me through the post-loan monitoring policy, and then I asked for a change:

> When a high alert repeats at stage 2, propose moving the due date first, and at the third high, propose splitting the installment. I want this to go ahead without asking the customer. Are there any issues?

The current flow pauses the replay at stage 2 and waits for the customer to pick a plan. In a demo that pause is awkward, and in my head the system already knew what to do.

## Four reasons not to

The agent didn't just start coding. It listed four problems.

First, moving a due date or splitting an installment changes the loan terms and the automatic debit date. Doing that without the borrower's consent can run into the scope of the debit authorization and prior-notice requirements, even when the change favours the borrower.

Second, it contradicted decisions we'd already written down. The post-loan escalation design, an ADR and the limitations document all assume that a schedule changes only after a customer choice and officer approval. Changing behaviour meant amending those too.

Third, the outcome could get worse. If the new date is also short of funds, it's still a miss. A move shifts all remaining installments, so splitting one afterwards could leave the second half up to about 25 days after its original date.

Fourth, notice. An automatic change only makes sense if the customer was actually told.

I asked for a version without the risk. The first answer kept consent but removed the parts I disliked: offer one change per stage with a one-click accept link, keep the schedule if there's no reply, and stop pausing the replay. I asked for other ideas, and got three more:

- **D.** Get consent up front, at loan application, for a clause that says these adjustments will be applied automatically within fixed limits.
- **E.** The same, but as a setting the customer can turn on later in the customer console.
- **F.** Debit on the marketplace payout date from the start, so alerts rarely need a schedule change. It changes the product, the ledger and the evaluations.

D was closest to what I had asked for, and it gave the change a consent basis. I picked D.

## There was nothing to sign

The agent found a gap right away. There is no step where the customer signs a loan agreement. When an officer approves, the loan document is created directly, and the only thing a customer consents to is data use on the application form.

So the consent went onto the application form, in the "Loan terms" card, as an **optional** checkbox. Making it required would mean borrowers agree just to get the loan. The text states the conditions (high alerts two and three weeks in a row), the actions (move the due date by up to 10 days, then split the next installment in half with the second half 15 days later), that a notice is sent, and that the customer can switch it off at any time for later stages. The value is copied from the application document to the loan document.

Safeguards came with it. A change applies only when the notice was actually sent. If a move isn't possible because there are fewer than two payout records, stage 2 is skipped and stage 3 still splits.

The consent record on the loan is small. It carries a terms version, so if the wording changes later we can still tell which wording this loan agreed to ([`auto_adjust.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/shared/auto_adjust.py)).

```python
AUTO_ADJUST_TERMS_VERSION = "aa-v1"

def consent_record(at: str) -> dict[str, Any]:
    return {"consented": True, "terms_version": AUTO_ADJUST_TERMS_VERSION, "consented_at": at, "withdrawn_at": None}
```

Switching off doesn't delete the record; it sets `withdrawn_at`. Both when it was agreed and when it was switched off should stay visible. The full design is in the [design spec](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-03-auto-plan-adjust-consent-design.md).

## Two questions from a reviewer

Before writing a plan, the agent had a separate reviewer read the design. It came back with two real questions.

Undo had no time to happen. The replay doesn't pause after an automatic change, and weeks follow each other within seconds. An "undo before the next week" button would almost never be clickable, and undoing after an overlap with a split got complicated. The recommendation was to drop undo and keep only "switch off". I agreed.

The 25-day overlap needed a rule. The recommendation was to keep it and mention it in the consent text, but I chose to skip instead: an installment that was already moved is not split again. That's simpler to explain on the form.

The reviewer also caught something hidden by the old pause. Weekly processing overwrote the whole loan document without an etag. A switch-off arriving mid-replay could be silently lost. Before, most decisions arrived while the replay was paused, so it never showed. The design now protects that field and a test checks that a switch-off survives an overlapping week.

An etag is the version marker Cosmos DB keeps on each document. A write can be made conditional on the version you read still being current ([optimistic concurrency control](https://learn.microsoft.com/azure/cosmos-db/nosql/database-transactions-optimistic-concurrency)). Converting all of weekly processing to that was too big for this change, so we took a narrower route: just before saving, re-read only the `auto_adjust` field from the store and carry it over. It's the only field a customer can change. During implementation two more leaks turned up (just before the stage decision, and the save when a replay starts), and they were closed the same way.

## One automatic change, in order

Within a week, an automatic adjustment runs as: compute the option → validate the new schedule → send the notice → apply only if the notice status is `sent`. The replay doesn't pause. The plan history records `decided_by: "auto"` and the terms version, so it's distinguishable from an officer-approved change. Skips record a reason too.

| Reason code | Meaning |
|---|---|
| `already_moved` | The installment to split was already moved |
| `no_options` | No option is available |
| `ambiguous_scheduled_debit` | The scheduled debit couldn't be identified, so the schedule is left alone |

Replays can be retried, so each change gets a `change_id` of the form `ac-<replay id>-s<stage>`, and a repeated week doesn't apply it twice. For code that moves money dates on its own, running twice and changing once is the first requirement.

## Executing in small pieces

I approved the plan and chose subagent-driven execution: a fresh implementer per task and a fresh reviewer before the next. The first task's reviewer found a length problem. An applicant ID can be 64 characters, and the notice includes a link with it. With the worst-case amounts and dates, the notice no longer fit the message limit. The notices were shortened and a parametrized test now checks both with a 64-character ID.

The customer message limit is 300 characters. The test builds the worst case on purpose: 100 original installments, $999,999.99 each, a 2027-12-31 date and a 64-character ID in the link, and checks that the contact policy still returns an empty list. Automatic notices are assembled by code, so guaranteeing their length is this test's job.

Seven tasks, then a whole-branch review with six findings. Five were fixed in code. The last was a sentence in the limitations document that described behaviour the code didn't have, so only the document changed. By the time the branch was ready, main had moved 37 commits ahead with conflicts in three console files. I had it merge main, re-run the tests, and open PR 61.

## The same day, the other way around

While that ran, in another session, I noticed one loan showed two consents in the customer console. The agent explained that it was intentional. The underwriting consent and the post-loan monitoring consent had different purposes and scopes, and monitoring could be withdrawn on its own.

That's sound in general, but this monitoring was a demo replay of 26 weeks, and the underwriting consent already lasts a year. I asked to drop the second one. Monitoring now reuses the underwriting consent and gets a token with a narrower scope from the mock provider. If an older loan's consent can't be reissued, the replay fails with a clear message instead of quietly creating a new consent. That was PR 60.

In the [design spec](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-03-monitoring-reuses-underwriting-consent-design.md), the hardest question was where the token would come from. The mock provider used to hand out a signed token once, when the consent was created, and it wasn't stored anywhere. The simplest path was to keep the application-time token and reuse it, but that means storing a 365-day, full-scope bearer token, so it was rejected. Instead the provider got `POST /consents/{consent_id}/token`. For a consent that isn't revoked or expired, it signs a new token with the same consent ID and a subset of the original scopes. Monitoring asks only for account, PG and marketplace. The post-loan raw files are stored in the underwriting consent's raw container as well, so a single withdrawal, expiry or purpose end deletes both.

So on one day I removed a consent and added one. Both decisions were about the same thing: whether the person had agreed to *this* use, at a moment when they could actually think about it. In AMALend, when a consent ends, the raw data collected under it is deleted and a [deletion proof](../day-21/) is kept.

## Takeaway

Consent is about timing as much as wording. Asking during an alert is too late to be calm and too slow for the system. Asking at application, with clear limits and an off switch, lets the system act quickly later. And when a request reaches the agent as "just do it", the useful reply isn't yes or no. It's why it's risky, and then a few ways to get what you wanted.
