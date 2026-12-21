---
layout: post
title: "One won is a payment, not a paid installment"
date: 2026-11-20 09:00:00 +0900
lang: en
ref: day-19
days: "2026-11-20"
permalink: /en/day-19/
summary: "A one-won debit exposed a ledger that could recognize a payment without knowing how much was still owed. Fixing the arithmetic was half the job; a payoff racing an approved notice was the other half."
---
[The last entry](../day-18/) started from an expected settlement that matched the ledger but hadn't reached the bank account. This time a similar question came up on the repayment side, after the loan was out. Suppose an installment of KRW 500,000 falls due. The account shows a debit of exactly one won for that loan. What should the officer see? Not “missed,” because money moved. Not “paid,” because KRW 499,999 is still owed. That single won turned out to be a better test than another full payment.

## How the one won turned up

I wasn't looking for it. After switching the coding model, I asked for an open review of the code and the business case. The first finding had nothing to do with models. The repayment check looked at the due date, the transfer description and whether a debit existed, but never compared the amount debited with the amount due. A synthetic one-won debit against a KRW 500,000 installment landed in `paid`, and the missed list came back empty. Every earlier demo had debited the full amount, so nothing had ever disagreed.

Before changing code, the agent asked a policy question instead of picking a rule itself. If a borrower pays KRW 300,000 of 500,000, or pays late and it's unclear which installment the money is for, should the ledger wait for manual reconciliation or allocate automatically? I chose automatic allocation to the oldest overdue installment, with the remaining balance going to the existing collections review. Either way, a partial payment never shows as paid and a duplicated transaction counts once. The [design note](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-11-20-repayment-pilot-design.md) added two more rules: surplus money isn't applied to installments not yet due, and a collections proposal for an installment paid in the meantime must not be sent. Real customer contact, changes to the deployed models and paid evaluation were out of scope. The work itself was broken down in the [implementation plan](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/plans/2026-11-20-repayment-pilot.md).

The question matters because, as set up in [episode 12](../day-12/), collections starts from missed installments in the repayment ledger.

## Follow the money, not the event

The old check effectively answered “did a debit happen?” and used that answer to close the installment. The new rule starts from a *confirmed debit for this loan*, allocates it to the oldest amount already due on the booking date, and carries the remaining balance forward. A debit for a different loan doesn't count, even if the amount and date look right.

The old rule in [`src/agents/repayment.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/agents/repayment.py) read: a payment is only a debit with the same transfer description on the due date itself. Amount wasn't part of the question. The new rule pulls debit selection into its own function:

```python
def repayment_debit(t: Transaction, loan_id: str | None) -> bool:
    return t.loan_id in (None, loan_id) and t.description == LENDER_DEBIT and t.amount_krw < 0
```

A different loan ID is filtered out; only older synthetic transactions with no loan ID are accepted. Selected debits are processed in booking-date order, each filling installments already due, oldest first, by `min(balance owed, debit left)`. The missed condition changed from “no debit on the due date” to “past due with a balance left”.

The one-won regression test feeds in exactly that kind of decoy: a debit from another loan, plus the real one-won debit twice. The expected result is narrow. Nothing is paid, the installment stays on the missed list, and one won from one transaction is allocated to it. Collections can then review only the KRW 499,999 balance. With two overdue installments, order matters too. A late payment has to reduce the older debt before it can count toward the newer one.

## Where did the last KRW 50,001 go?

Here's the more revealing case. Each installment is KRW 500,000. One won was already booked against the oldest unpaid installment. A debit of KRW 250,000 arrives on December 9, followed by KRW 800,000 on December 10, when the next installment falls due. The installment after that isn't due until December 11.

| After processing | Oldest installment: still owed | December 10 installment | What the ledger applied |
| --- | ---: | --- | --- |
| The original one won | 499,999 | Not yet due | 1 to the oldest |
| December 9 debit | 249,999 | Not yet due | 250,000 to the oldest |
| December 10 debit | 0 | Paid in full | 249,999 to the oldest; 500,000 to the next |

That leaves `800,000 − 249,999 − 500,000 = 50,001` won from the last debit **not allocated to these installments**. The test makes no claim about refunding it or holding it as a credit; the [limitations document](https://github.com/freeman9844/ms-ama-04/blob/main/docs/limitations.md) says so too. What it establishes is narrower: tomorrow's installment must not turn green today.

The test also scrambles its inputs: the later debit comes first, the earlier one appears twice, and transaction IDs already recorded against older installments are replayed. Sorting by booking date protects the order; tracking applied transactions stops a duplicate from becoming new money. Final balances alone would be a weak assertion, so the test checks **which debit paid which installment, and how much of it was used**.

## Green suites, then two rounds of review

The first implementation passed 1,434 agent, orchestrator and console tests. An independent review of the diff still found four problems, none in the allocation arithmetic. They were in the paths around it. An approved but undelivered contact was resent on retry *before* the balance was rechecked. A rescheduled plan deleted every repayment debit on the old due date, including a genuine catch-up payment. The contact limit after a late partial payment used the contractual due date instead of the current replay date. And the missed-installment count treated cured installments inconsistently.

After those fixes, a final integrated review reproduced three more failures:

| What the reviewer set up | What went wrong |
| --- | --- |
| Ran the payoff week between the balance check and the contact-log write | A stale first contact was recorded; the write checked only the contact log's version, which payoff doesn't touch |
| Seven contacts on December 5, a case for a December 2 installment, replay processed through December 6 | The seven-day window ended on December 2, missed those contacts, and would have allowed an eighth |
| Rescheduled an older flow whose synthetic debit had no installment key | The moved debit was added without the original being removed, doubling the debit on screen |

## What if someone is already preparing the notice?

The first row matters most. An officer could approve a collection notice, the borrower could finish paying, and the stale notice could still go out. As set in [episode 14](../day-14/), the collections agent only proposes; a contact goes out after an officer approves. A person takes time to press approve, so state changing in between is the normal case, not an edge case. Checking the balance when the page opens doesn't close that gap, and neither does checking it just before an unconditional write.

The case document and the contact log share a Cosmos DB [partition](https://learn.microsoft.com/en-us/azure/cosmos-db/partitioning-overview) keyed by loan. The contact is now written in one [transactional batch](https://learn.microsoft.com/en-us/azure/cosmos-db/transactional-batch), each document conditioned on the version that was read. If payment wins the race, the batch fails, the handler re-reads, sees a zero balance and records nothing, even on redelivery. If the contact was recorded first, a later payment keeps that one receipt rather than rewriting history. Contact limits now count through the end of the last processed week. For older synthetic flows where a debit can't be safely matched to an installment, new plan changes are held and replays of approved ones stop with `ambiguous_scheduled_debit` instead of guessing. Flows never rescheduled still read normally.

“The version that was read” is the `_etag` Cosmos DB attaches to every document and changes on each write. Conditioning a write on it is [optimistic concurrency control](https://learn.microsoft.com/en-us/azure/cosmos-db/nosql/database-transactions-optimistic-concurrency). The core of the method added to the store adapter ([`src/orchestrator/journey/adapters.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/orchestrator/journey/adapters.py)):

```python
operations = [
    ("replace", (d["id"], d), {"if_match_etag": d["_etag"]}) if d.get("_etag") else ("create", (d,))
    for d in documents
]
try:
    self._db.get_container_client(container).execute_item_batch(
        batch_operations=operations, partition_key=partition_key)
except CosmosBatchOperationError as exc:
    if exc.status_code in (404, 409, 412):
        return False
    raise
```

A 412 (version mismatch), 409 (already created) or 404 (deleted meanwhile) all mean “the state I read is gone”, so the method returns `False` and the caller re-reads. The case document and the contact log go in together as `[case, doc]`, so if either changed, neither is written.

## What each check proves

The 232 focused tests and the full suite (5,516 passed, 140 skipped, one known failure in an unrelated README-link test) cover the logic against a local store. They don't show that the real service honors a conditional batch; the SDK encoding had only been checked offline. Cosmos DB public access is off, reachable only through a [private endpoint](https://learn.microsoft.com/en-us/azure/cosmos-db/how-to-configure-private-endpoints), and the existing check job is read-only. So, with my approval, the agent created a temporary manual [Container Apps job](https://learn.microsoft.com/en-us/azure/container-apps/jobs) inside the private network (the in-network job approach is [ADR-008](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-008-vnet-jobs-for-eval-ops.md)). It used the app's existing [managed identity](https://learn.microsoft.com/en-us/entra/identity/managed-identities-azure-resources/overview), touched only a synthetic partition, and ran both orderings: payoff first recorded no contact, delivery first kept the existing receipt. The test documents and the job were then deleted, with firewall rules and role assignments untouched.

Deployment surfaced one more dependency. The installment key on new repayment debits comes from the mock API, not Functions. Deploying only Functions and the console would have made every new replay look like an older flow and blocked plan changes, so all three went out together. A smoke test passed, and the review screen, in both languages, no longer presents expected settlements as money already in the account. None of this is a load test; it shows the two orderings behave correctly on the real store.

## Takeaway

The useful test wasn't “can we detect a repayment?” It was “after this particular won moves, what may we still ask the borrower to pay?” That's a question the ledger has to answer before the assistant drafts anything, and it has to answer it again when the notice is actually written.
